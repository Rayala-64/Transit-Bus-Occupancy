// These types mirror backend/schemas.py and the WebSocket frames in backend/live.py. Change them together.

export type CrowdingLevel = "LOW" | "MODERATE" | "HIGH";

export interface Stop {
  sequence: number;
  stop_id: string;
  name: string;
  lat: number;
  lon: number;
  cum_dist_m: number;
}

export interface Direction {
  direction_id: 0 | 1;
  headsign: string | null;
  shape_id: string;
  stops: Stop[];
  polyline: [number, number][]; // [lat, lon]
}

export interface Route {
  route_id: string;
  short_name: string;
  long_name: string | null;
  directions: Direction[];
}

export interface Bus {
  vehicle_id: string;
  route_id: string;
  route_name: string;
  direction_id: 0 | 1;
  latitude: number;
  longitude: number;
  speed_kmph: number;
  delay_sec: number;
  vehicle_status: string;
  telemetry_time: string;
  stop_sequence: number;
  current_stop_id: string;
  current_stop_name: string | null;
  next_stop_id: string | null;
  next_stop_name: string | null;
  current_occupancy: number | null;
  capacity: number | null;
  occupancy_pct: number | null;
  crowding_level: CrowdingLevel | null;
  headway_sec: number | null;
  occupancy_time: string | null;
  predicted_occupancy_pct: number | null;
  predicted_crowding_level: CrowdingLevel | null;
  predicted_next_stop_id: string | null;
  predicted_next_stop_name: string | null;
  prediction_time: string | null;
}

export interface OccupancyPoint {
  time: string;
  stop_id: string;
  stop_name: string | null;
  stop_sequence: number;
  current_occupancy: number;
  occupancy_pct: number;
  crowding_level: CrowdingLevel;
}

export interface PredictionPoint {
  time: string;
  current_stop_id: string;
  current_stop_name: string | null;
  predicted_next_stop_id: string;
  predicted_next_stop_name: string | null;
  predicted_occupancy_pct: number;
  predicted_crowding_level: CrowdingLevel;
}

export interface VehicleDetail {
  bus: Bus;
  occupancy_history: OccupancyPoint[];
  prediction_history: PredictionPoint[];
}

export interface Alert {
  alert_id: string;
  created_at: string;
  route_id: string;
  route_name: string | null;
  vehicle_id: string;
  stop_id: string;
  stop_name: string | null;
  alert_type: string;
  severity: string;
  occupancy_pct: number;
  predicted_occupancy_pct: number | null;
  message: string;
}

export interface WindowPoint {
  window_start: string;
  window_end: string;
  avg_occupancy_pct: number;
  total_boardings: number;
  total_alightings: number;
  max_delay_sec: number | null;
}

export interface RouteAnalytics {
  route_id: string;
  route_name: string;
  windows: WindowPoint[];
  buses: Bus[];
}

export interface ApproachingBus {
  bus: Bus;
  stops_away: number;
  eta_minutes?: number | null;
  boarding_status?: "approaching" | "turnaround" | "boarding" | "unavailable";
}

export interface Trip {
  route_id: string;
  route_name: string;
  direction_id: 0 | 1;
  headsign: string | null;
  from_stop: Stop;
  to_stop: Stop;
  stops: Stop[];
  buses_on_leg: Bus[];
  approaching: ApproachingBus[];
}

export interface KafkaPartitionLag {
  topic: string;
  partition: number;
  end_offset: number | null;
  committed_offset: number;
  lag: number | null;
}

export interface SystemMetrics {
  database: {
    status: "up" | "down";
    rows: Record<string, number>;
    latest_event_time: string | null;
    buses_reporting: number;
  };
  kafka: { status: "ok" | "no_checkpoint" | "unavailable"; batch: number | null; partitions: KafkaPartitionLag[]; total_lag: number | null };
  quarantine_count: number;
}

// ---- Pipeline monitor (backend/pipeline.py)
export interface TopicPartition {
  partition: number;
  start_offset: number;
  end_offset: number;
  messages: number;
  spark_offset: number | null;
  lag: number | null;
}

export interface TopicInfo {
  name: string;
  tracked_by_spark: boolean;
  partitions: TopicPartition[];
  total_messages: number;
  total_end_offset: number;
  total_lag: number | null;
}

export interface PipelineTopics {
  status: "ok" | "unavailable";
  spark_batch: number | null;
  topics: TopicInfo[];
  server_time: string;
}

// ---- WebSocket frames (backend/live.py)
export interface LiveStatus {
  db: "up" | "down";
  buses_reporting: number;
  latest_event_time: string | null;
  data_age_sec: number;
  clients: number;
  server_time: string;
}

export type LiveFrame =
  | { v: 1; type: "SNAPSHOT"; data: { buses: Bus[]; alerts: Alert[]; status: LiveStatus } }
  | { v: 1; type: "FLEET_UPDATE"; data: { buses: Bus[]; removed: string[] } }
  | { v: 1; type: "NEW_ALERT"; data: Alert }
  | { v: 1; type: "STATUS"; data: LiveStatus };

// ---- AI assistant (backend/agent/schemas.py)
export type AssistantRole = "commuter" | "operator";
export type ActionType = "DISPATCH_RESERVE_BUS" | "HOLD_AT_STOP_FOR_HEADWAY" | "SHORT_TURN_BUS";

export interface AgentStatus {
  available: boolean;
  provider: string;
  model: string;
  max_message_chars: number;
}

export interface ToolTraceItem {
  tool: string;
  args: Record<string, unknown>;
  output: unknown;
}

export interface PendingAction {
  action_type: ActionType;
  route_id: string;
  route_name: string;
  target_vehicle_id: string | null;
  target_stop_id: string | null;
  target_stop_name: string | null;
  rationale: string;
}

export interface ExecutionEvent {
  node: string;
  tools: string[];
  elapsed_ms?: number | null;
}

interface TurnExecution {
  run_id?: string;
  events?: ExecutionEvent[];
  duration_ms?: number | null;
}

export interface ChatResponse extends TurnExecution {
  thread_id: string;
  reply: string;
  delegated_to: "commuter_agent" | "operator_agent";
  status: "DONE" | "PENDING_APPROVAL";
  tool_traces: ToolTraceItem[];
  pending_action: PendingAction | null;
  ungrounded_numbers: string[];
}

export interface ApproveResponse extends TurnExecution {
  thread_id: string;
  reply: string;
  status: "DONE";
  decision: "APPROVED" | "REJECTED";
  action_id: number;
}

export interface ActionRow {
  action_id: number;
  decided_at: string;
  sim_time: string | null;
  status: "APPROVED" | "REJECTED";
  action_type: ActionType;
  route_id: string;
  route_name: string | null;
  target_vehicle_id: string | null;
  target_stop_id: string | null;
  target_stop_name: string | null;
  rationale: string;
}
