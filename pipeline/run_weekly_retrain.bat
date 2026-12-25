@echo off
REM Weekly candidate training with the live two-job progress monitor.
REM Existing arguments still configure the global trainer, e.g. --threads 4.
REM Monitor options: run_pipeline.bat weekly --progress plain --training-args --threads 4
REM See docs/CLI_PROGRESS.md. Candidates are saved without changing serving models.
call "%~dp0run_pipeline.bat" weekly --training-args %*
exit /b %errorlevel%
