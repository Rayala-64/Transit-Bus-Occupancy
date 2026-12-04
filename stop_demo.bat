@echo off
rem Stops everything start_demo.bat started. Data stays in the database.
cd /d "%~dp0"
echo Stopping the demo...
docker rm -f bmtc-spark-demo >nul 2>&1
taskkill /fi "WINDOWTITLE eq Bus-Pulse Simulator*" /t /f >nul 2>&1
taskkill /fi "WINDOWTITLE eq Bus-Pulse API*" /t /f >nul 2>&1
taskkill /fi "WINDOWTITLE eq Bus-Pulse Dashboard*" /t /f >nul 2>&1
taskkill /fi "WINDOWTITLE eq Bus-Pulse Spark*" /t /f >nul 2>&1
docker compose stop kafka timescaledb
echo Stopped.
pause
