# Install requested collector packages into a workspace-local library.
script <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1])
root <- dirname(normalizePath(script, winslash = "/", mustWork = TRUE))
library_dir <- file.path(root, ".library")
dir.create(library_dir, recursive = TRUE, showWarnings = FALSE)
.libPaths(c(library_dir, .libPaths()))
options(repos = c(CRAN = "https://cloud.r-project.org"), timeout = 120)
if (.Platform$OS.type == "windows") options(pkgType = "binary")

args <- commandArgs(TRUE)
if ("--bootstrap" %in% args) {
  needed <- c("remotes", "jsonlite", "digest", "httr2")
  missing <- needed[!vapply(needed, requireNamespace, logical(1), quietly = TRUE)]
  if (length(missing)) install.packages(missing, lib = library_dir, dependencies = NA)
  quit(status = if (all(vapply(needed, requireNamespace, logical(1), quietly = TRUE))) 0 else 1)
}
if (!requireNamespace("jsonlite", quietly = TRUE)) stop("Run setup.R --bootstrap first")
pins <- jsonlite::fromJSON(file.path(root, "packages.json"), simplifyVector = FALSE)
for (name in names(pins$packages)) {
  pin <- pins$packages[[name]]
  valid <- requireNamespace(name, quietly = TRUE) &&
    as.character(packageVersion(name)) == pin$version &&
    identical(unname(packageDescription(name)$RemoteSha), pin$sha)
  if (!valid && "--install" %in% args) {
    if (!requireNamespace("remotes", quietly = TRUE)) stop("Run setup.R --bootstrap first")
    remotes::install_github(paste0(pin$repository, "@", pin$sha), lib = library_dir,
                           auth_token = NULL,
                           dependencies = NA, upgrade = "never", build = FALSE,
                           build_vignettes = FALSE, quiet = FALSE)
    valid <- requireNamespace(name, quietly = TRUE) && as.character(packageVersion(name)) == pin$version &&
      identical(unname(packageDescription(name)$RemoteSha), pin$sha)
  }
  cat(name, if (valid) "OK" else "MISSING_OR_WRONG_VERSION", "\n")
  if (!valid) stop(paste("Install pinned package:", name))
}
cat("R collector dependencies ready in", library_dir, "\n")
