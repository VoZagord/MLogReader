# Збірка / Сборка автономной настольной программы MLogReader.exe через PyInstaller
python -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --windowed `
  --name MLogReader `
  run.py

if (-not (Test-Path "dist\api_key.txt")) {
  if (Test-Path "api_key.txt") {
    Copy-Item "api_key.txt" "dist\api_key.txt"
  } elseif (Test-Path "api_key.example.txt") {
    Copy-Item "api_key.example.txt" "dist\api_key.txt"
  }
}
