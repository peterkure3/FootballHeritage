# Offline collector. Only the Python launcher supplies configuration/credentials.
script <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1])
root <- dirname(normalizePath(script, winslash = "/", mustWork = TRUE))
.libPaths(c(file.path(root, ".library"), .libPaths()))
if (.Platform$OS.type == "windows") {
  selected_locale <- Sys.setlocale("LC_CTYPE", "English_United States.utf8")
  if (!nzchar(selected_locale)) stop("A UTF-8 Windows locale is required")
}
options(timeout = 60, hoopR.verbose = FALSE, oddsapiR.verbose = FALSE)
Sys.setenv(TZ = "UTC")
required <- c("jsonlite", "digest", "oddsapiR", "hoopR", "ncaahoopR")
if (!all(vapply(required, requireNamespace, logical(1), quietly = TRUE))) stop("Run pipeline/r/setup.R first")
pins <- jsonlite::fromJSON(file.path(root, "packages.json"), simplifyVector = FALSE)
for (p in names(pins$packages)) {
  if (as.character(packageVersion(p)) != pins$packages[[p]]$version ||
      !identical(unname(packageDescription(p)$RemoteSha), pins$packages[[p]]$sha)) stop("R package revision mismatch")
}
cfg <- jsonlite::fromJSON(commandArgs(TRUE)[1], simplifyVector = FALSE)
dir.create(cfg$output, recursive = TRUE, showWarnings = FALSE)
stamp <- function() format(Sys.time(), "%Y-%m-%dT%H:%M:%OS6Z", tz = "UTC")
started <- stamp()
artifacts <- list(); failures <- list(); calls <- 0L
blocked <- character()
save_frame <- function(name, kind, sport, package, fun, args, frame) {
  file <- paste0(name, ".jsonl")
  con <- file(file.path(cfg$output, file), "wb")
  tryCatch(jsonlite::stream_out(as.data.frame(frame), con, verbose = FALSE, na = "null", digits = NA),
           finally = close(con))
  artifacts[[length(artifacts) + 1L]] <<- list(file = file, kind = kind, sport = sport, package = package,
    function_name = fun, arguments = args, observed_at = stamp(), rows = nrow(frame),
    credits_remaining = attr(frame, "oddsapiR_requests_remaining"),
    credits_last = attr(frame, "oddsapiR_requests_last"),
    sha256 = digest::digest(file = file.path(cfg$output, file), algo = "sha256"))
  cat(name, nrow(frame), "rows\n")
}
fetch_frame <- function(name, kind, sport, package, fun, args, provider) {
  if (provider %in% blocked) return(NULL)
  if (calls >= cfg$max_calls) {
    failures[[length(failures) + 1L]] <<- list(source = name, reason = "Package call budget exhausted")
    return(NULL)
  }
  calls <<- calls + 1L
  result <- tryCatch(withCallingHandlers(do.call(getExportedValue(package, fun), args),
    message = function(m) invokeRestart("muffleMessage"),
    warning = function(w) invokeRestart("muffleWarning")), error = function(e) NULL)
  if (!is.data.frame(result) || !any(grepl("hoopR_data|oddsapiR_data", class(result)))) {
    failures[[length(failures) + 1L]] <<- list(source = name, provider = provider,
      reason = "Provider/package call failed; no typed successful result")
    blocked <<- unique(c(blocked, provider))
    return(NULL)
  }
  save_frame(name, kind, sport, package, fun, args, result)
  Sys.sleep(0.4)
  result
}
college_window <- function(kind, season, start, end, name, depth = 0L) {
  args <- list(season = season, start_date_range = start, end_date_range = end)
  result <- fetch_frame(name, paste0("hoopr_", kind), "ncaab", "hoopR", paste0("cbbd_", kind), args, "cbbd")
  if (is.null(result) || nrow(result) < 3000L) return(invisible(NULL))
  # Keep the capped parent for audit, but the importer accepts leaf windows only.
  artifacts[[length(artifacts)]]$truncated <<- TRUE
  a <- as.POSIXct(start, format = "%Y-%m-%dT%H:%M:%OSZ", tz = "UTC")
  b <- as.POSIXct(end, format = "%Y-%m-%dT%H:%M:%OSZ", tz = "UTC")
  if (depth >= 12L || as.numeric(difftime(b, a, units = "days")) <= 1) {
    failures[[length(failures) + 1L]] <<- list(source = name, reason = "Unresolved 3000-game response cap")
    return(invisible(NULL))
  }
  middle <- a + as.numeric(difftime(b, a, units = "secs")) / 2
  fmt <- function(value) format(value, "%Y-%m-%dT%H:%M:%OS3Z", tz = "UTC")
  college_window(kind, season, fmt(a), fmt(middle), paste0(name, "-a"), depth + 1L)
  college_window(kind, season, fmt(middle + 0.001), fmt(b), paste0(name, "-b"), depth + 1L)
}

# Read package-provided identity data; these are context, never bookmaker odds.
lookup <- new.env(parent = emptyenv())
data("ids", package = "ncaahoopR", envir = lookup)
data("dict", package = "ncaahoopR", envir = lookup)
for (name in c("ids", "dict")) save_frame(paste0("ncaahoopr-", name), "team_identity", "ncaab", "ncaahoopR", "data", list(dataset = name), lookup[[name]])

keys <- c(ncaab = "basketball_ncaab", nfl = "americanfootball_nfl", ncaaf = "americanfootball_ncaaf")
for (sport in unlist(cfg$sports)) {
  fetch_frame(paste0(sport, "-events"), "oddsapi_events", sport, "oddsapiR", "toa_sports_events",
              list(sport_key = keys[[sport]]), "oddsapi_events")
  fetch_frame(paste0(sport, "-odds"), "oddsapi_odds", sport, "oddsapiR", "toa_sports_odds",
              list(sport_key = keys[[sport]], regions = cfg$regions, markets = "h2h,spreads,totals", odds_format = "decimal"), "oddsapi_odds")
  for (i in seq_along(cfg$snapshots)) fetch_frame(paste0(sport, "-history-", i), "oddsapi_history", sport, "oddsapiR", "toa_sports_odds_history",
    list(sport_key = keys[[sport]], date = cfg$snapshots[[i]], regions = cfg$regions, markets = "h2h,spreads,totals", odds_format = "decimal"), "oddsapi_history")
}
if ("ncaab" %in% unlist(cfg$sports)) for (year in unlist(cfg$years)) for (kind in c("games", "lines")) {
  college_window(kind, as.integer(year) + 1L, cfg$start, cfg$end, paste0("hoopr-", year, "-", kind))
}
versions <- lapply(names(pins$packages), function(p) list(package = p, version = as.character(packageVersion(p)), sha = packageDescription(p)$RemoteSha))
manifest <- list(schema_version = 1L, captured_at = started, completed_at = stamp(), artifacts = artifacts,
  failures = failures, package_calls = calls, packages = versions, R_version = R.version.string,
  dependency_versions = as.list(setNames(installed.packages()[, "Version"], installed.packages()[, "Package"])))
temp <- file.path(cfg$output, "manifest.tmp")
jsonlite::write_json(manifest, temp, auto_unbox = TRUE, pretty = TRUE, null = "null")
if (!file.rename(temp, file.path(cfg$output, "manifest.json"))) stop("Cannot publish R manifest")
quit(status = if (length(failures)) 2L else 0L)
