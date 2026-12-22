@echo off
rem Zapusk na Windows: dvoinoi klik po etomu failu
chcp 65001 >nul
cd /d "%~dp0"
set PY=py -3
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul || set PY=python
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul || goto nopython
if not exist .venv\Scripts\python.exe %PY% -m venv .venv
if errorlevel 1 goto failed
fc /b requirements.txt .venv\installed.txt >nul 2>nul && goto run
echo Устанавливаю компоненты, первый раз это занимает несколько минут...
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt .venv\installed.txt >nul
:run
.venv\Scripts\python.exe run.py
pause
exit /b
:nopython
echo Нужен Python 3.10 или новее: https://www.python.org/downloads/
echo При установке отметь "Add python.exe to PATH".
pause
exit /b 1
:failed
echo Установка не удалась. Сообщение об ошибке выше.
pause
exit /b 1
