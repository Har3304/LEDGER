@echo off
rem Push this folder to a new, empty, private GitHub repository.
rem Usage: push_to_github.bat https://github.com/^<you^>/^<repository^>.git
setlocal
if "%~1"=="" (
  echo Usage: push_to_github.bat https://github.com/^<you^>/^<repository^>.git
  exit /b 1
)
where git >nul 2>nul
if errorlevel 1 (
  echo Git is not installed. Install it from https://git-scm.com/download/win and run this again.
  exit /b 1
)
cd /d "%~dp0"
if exist ".env" (
  git check-ignore -q .env
  if errorlevel 1 (
    echo .env exists and is not ignored. Refusing to continue so that no secret is pushed.
    exit /b 1
  )
)
if not exist ".git" (
  git init -b main
  if errorlevel 1 exit /b 1
)
git config user.name >nul 2>nul
if errorlevel 1 (
  echo Git does not know your name yet. Run these two commands once, then run this script again:
  echo   git config --global user.name "Your Name"
  echo   git config --global user.email "you@example.com"
  exit /b 1
)
git add -A
git diff --cached --quiet
if errorlevel 1 (
  git commit -q -m "LEDGER: reversible close rehearsal"
  if errorlevel 1 exit /b 1
)
git branch -M main
git remote remove origin >nul 2>nul
git remote add origin "%~1"
echo.
echo Pushing to %~1
echo When GitHub asks for a password, paste a personal access token, not your account password.
echo.
git push -u origin main
if errorlevel 1 (
  echo.
  echo Push failed. Check that the repository exists, is empty, and that the token has the "repo" scope.
  exit /b 1
)
echo.
echo Done. The repository is at %~1
endlocal
