@echo off
rem One-click demo start. Opens the API, the dashboard, Spark and the simulator in their own windows.
rem Reuse real-time storage and checkpoints across launches.
cd /d "%~dp0"
title Bus-Pulse demo launcher

echo.
echo  Starting Bus-Pulse in real time. Previous data will be kept.

docker info >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop is not running. Start it, wait until it says "running", then run this again.
  pause
  exit /b 1
)

echo.
docker inspect bmtc-spark-demo >nul 2>&1
if not errorlevel 1 (
  echo Bus-Pulse Spark already exists. Stop the previous run before starting another.
  pause
  exit /b 1
)
echo [1/6] Starting Kafka and the database...
docker compose up -d --wait kafka timescaledb
if errorlevel 1 ( echo Could not start Kafka/database. & pause & exit /b 1 )

echo [2/6] Making sure the tables and routes exist...
.venv\Scripts\python -m db.apply_schema
if errorlevel 1 ( echo Could not prepare the database. & pause & exit /b 1 )
.venv\Scripts\python -m db.gtfs_reference
if errorlevel 1 ( echo Could not load the routes. & pause & exit /b 1 )

echo [3/6] Checking real-time topics...
.venv\Scripts\python -m infra.kafka.create_topics
if errorlevel 1 ( echo Could not prepare Kafka topics. & pause & exit /b 1 )

echo [4/6] Starting the API and the dashboard...
start "Bus-Pulse API" cmd /k ".venv\Scripts\python -m uvicorn backend.main:app_factory --factory --port 8000"
start "Bus-Pulse Dashboard" cmd /k "cd frontend && npm run dev"

echo [5/6] Starting Spark (takes about a minute to get ready)...
start "Bus-Pulse Spark" cmd /k "docker compose run --rm --name bmtc-spark-demo spark python -m streaming.spark_streaming_job"
timeout /t 60 /nobreak >nul

echo [6/6] Starting the bus simulator at device time, 1x speed...
start "Bus-Pulse Simulator" cmd /k ".venv\Scripts\python -m simulator.controller --config config\sim_demo.yaml --publish"

echo.
echo  Done. Open Google Chrome at:  http://localhost:3000
echo  Buses appear on the map after a minute or two. Use stop_demo.bat when you finish.
timeout /t 5 /nobreak >nul
start chrome http://localhost:3000 2>nul || start http://localhost:3000
