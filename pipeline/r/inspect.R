# Dependency and interface diagnostics; never print provider key values.
script <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1])
root <- dirname(normalizePath(script, winslash = "/"))
.libPaths(c(file.path(root, ".library"), .libPaths()))
if (.Platform$OS.type == "windows") Sys.setlocale("LC_CTYPE", "English_United States.utf8")
for (p in c("oddsapiR", "hoopR", "ncaahoopR")) {
  if (!requireNamespace(p, quietly = TRUE)) { cat(p, "MISSING\n"); next }
  cat(p, as.character(packageVersion(p)), "\n")
}
if (requireNamespace("oddsapiR", quietly = TRUE)) {
  cat("oddsapiR key lookup implementation:\n")
  print(body(getFromNamespace("toa_key", "oddsapiR")))
  cat("oddsapiR output class constructor:\n")
  print(body(getFromNamespace("make_toa_data", "oddsapiR")))
}
if (requireNamespace("hoopR", quietly = TRUE)) {
  cat("hoopR::cbbd_games arguments:\n"); print(formals(hoopR::cbbd_games))
  cat("hoopR::cbbd_lines arguments:\n"); print(formals(hoopR::cbbd_lines))
  if ("--providers" %in% commandArgs(TRUE)) {
    redact <- function(message) {
      for (key in Sys.getenv(c("CBBD_API_KEY", "CFBD_API_KEY", "CFBD_API_TOKEN", "ODDS_API_KEY", "THE_ODDS_API_KEY"))) {
        if (nzchar(key)) message <- gsub(key, "[REDACTED]", message, fixed = TRUE)
      }
      message
    }
    result <- withCallingHandlers(hoopR::cbbd_games(season = 2027, start_date_range = "2026-11-08T00:00:00Z", end_date_range = "2026-11-09T00:00:00Z"),
      message = function(m) { cat("PROVIDER:", redact(conditionMessage(m)), "\n"); invokeRestart("muffleMessage") },
      warning = function(w) { cat("WARNING:", redact(conditionMessage(w)), "\n"); invokeRestart("muffleWarning") })
    cat("RESULT:", paste(class(result), collapse = ","), nrow(result), "rows\n")
  }
}
