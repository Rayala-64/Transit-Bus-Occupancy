import type { LiveFrame } from "@/types/transit";

/** Wait before reconnect attempt number `attempt` (0, 1, 2 ...): 1 s, 2 s, 4 s, 8 s, then 10 s at most. */
export function backoffDelayMs(attempt: number): number {
  return Math.min(1000 * 2 ** attempt, 10_000);
}

export type Connection = "connecting" | "open" | "closed";

/** Keeps a WebSocket open: reconnects with backoff, and the server sends a fresh SNAPSHOT on every connect. Returns a stop function. */
export function connectLive(
  url: string,
  onFrame: (frame: LiveFrame) => void,
  onConnection: (state: Connection) => void,
): () => void {
  let socket: WebSocket | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let attempt = 0;
  let stopped = false;

  const open = () => {
    if (stopped) return;
    onConnection("connecting");
    socket = new WebSocket(url);
    socket.onopen = () => {
      attempt = 0;
      onConnection("open");
    };
    socket.onmessage = (event) => {
      try {
        const frame = JSON.parse(event.data as string) as LiveFrame;
        if (frame.v === 1) onFrame(frame);
      } catch {
        /* ignore a malformed frame */
      }
    };
    socket.onclose = () => {
      if (stopped) return;
      onConnection("closed");
      timer = setTimeout(open, backoffDelayMs(attempt++));
    };
    socket.onerror = () => socket?.close();
  };

  open();
  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    if (socket) {
      socket.onclose = null;
      socket.close();
    }
  };
}
