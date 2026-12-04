@echo off
rem One-click demo start. Opens the API, the dashboard, Spark and the simulator in their own windows.
rem It starts from a CLEAN slate (deletes the previous demo data) so Spark and the simulator agree.
cd /d "%~dp0"
title Bus-Pulse demo launcher

echo.
echo  This starts the whole demo and DELETES the previous demo data
echo  (events, predictions, alerts, Spark progress). Routes, stops and the model are kept.
echo.
set /p OK="Continue? (Y/N): "
if /i not "%OK%"=="Y" exit /b 0

docker info >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop is not running. Start it, wait until it says "running", then run this again.
  pause
  exit /b 1
)

echo.
echo [1/6] Starting Kafka and the database...
docker compose up -d --wait kafka timescaledb
if errorlevel 1 ( echo Could not start Kafka/database. & pause & exit /b 1 )

echo [2/6] Making sure the tables and routes exist...
.venv\Scripts\python -m db.apply_schema
.venv\Scripts\python -m db.gtfs_reference

echo [3/6] Cleaning the previous run...
docker rm -f bmtc-spark-demo >nul 2>&1
for %%T in (vehicle-telemetry passenger-flow occupancy-state predictions alerts) do (
  docker compose exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic %%T >nul 2>&1
)
.venv\Scripts\python -m infra.kafka.create_topics
docker compose exec -T timescaledb psql -U bmtc -d bmtc -c "TRUNCATE vehicle_telemetry, passenger_flow, occupancy_state, predictions, alerts, window_aggregate, operator_actions"
if exist checkpoints rmdir /s /q checkpoints
if exist data\quarantine rmdir /s /q data\quarantine

echo [4/6] Starting the API and the dashboard...
start "Bus-Pulse API" cmd /k ".venv\Scripts\python -m uvicorn backend.main:app_factory --factory --port 8000"
start "Bus-Pulse Dashboard" cmd /k "cd frontend && npm run dev"

echo [5/6] Starting Spark (takes about a minute to get ready)...
start "Bus-Pulse Spark" cmd /k "docker compose run --rm --name bmtc-spark-demo spark python -m streaming.spark_streaming_job"
timeout /t 60 /nobreak >nul

echo [6/6] Starting the bus simulator (12 simulated hours, 10x speed, about 72 minutes)...
start "Bus-Pulse Simulator" cmd /k ".venv\Scripts\python -m simulator.controller --config config\sim_demo.yaml --publish --defects --hours 12"

echo.
echo  Done. Open Google Chrome at:  http://localhost:3000
echo  Buses appear on the map after a minute or two. Use stop_demo.bat when you finish.
timeout /t 5 /nobreak >nul
start chrome http://localhost:3000 2>nul || start http://localhost:3000
