@echo off
cd /d "%~dp0"
echo FREDO ST - laboratorio local, no transmite entre dos equipos.
set /p "MEDIA=Ruta completa del MP4 (o PATRON para prueba sintetica): "
if /i "%MEDIA%"=="PATRON" (
  python deploy.py demo --preview --browser
  goto end
)
if not exist "%MEDIA%" (
  echo ERROR: archivo inexistente. No se inicia otra fuente.
  goto end
)
python deploy.py demo --video "%MEDIA%" --audit-reference --preview --browser
:end
pause
