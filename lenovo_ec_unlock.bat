@echo off
rem Перетащите дамп(ы) EC Lenovo ThinkPad на этот файл.
setlocal
set "SCRIPT=%~dp0lenovo_ec_unlock.py"
where py >nul 2>nul && (py "%SCRIPT%" %* & goto :done)
where python >nul 2>nul && (python "%SCRIPT%" %* & goto :done)
echo Python не найден. Установите Python и повторите.
pause
:done
endlocal
