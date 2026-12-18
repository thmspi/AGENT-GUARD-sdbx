import { SessionExpired } from "./auth";

export type RunState =
  | "pending"
  | "checking"
  | "generating"
  | "complete"
  | "stopped"
  | "failed";
export type Turn = {
  id: string;
  prompt: string;
  reply: string;
  state: RunState;
  stage: number;
  createdAt?: number;
};
export type Conversation = { id: string; title: string; turns: Turn[] };

const states: RunState[] = [
  "pending",
  "checking",
  "generating",
  "complete",
  "stopped",
  "failed",
];
export async function loadHistory(
  token: string,
  signal?: AbortSignal,
): Promise<Conversation[]> {
  const response = await fetch("/api/v1/chat/history", {
    headers: { Authorization: token },
    signal,
  });
  if (response.status === 401) throw new SessionExpired();
  if (!response.ok) throw new Error("History unavailable");
  const data: unknown = await response.json();
  if (
    !Array.isArray(data) ||
    !data.every(
      (conversation) =>
        conversation &&
        typeof conversation.id === "string" &&
        typeof conversation.title === "string" &&
        Array.isArray(conversation.turns) &&
        conversation.turns.every(
          (turn: Turn) =>
            turn &&
            typeof turn.id === "string" &&
            typeof turn.prompt === "string" &&
            typeof turn.reply === "string" &&
            states.includes(turn.state) &&
            Number.isInteger(turn.stage) &&
            turn.stage >= 0 &&
            turn.stage <= 3,
        ),
    )
  ) {
    throw new Error("Invalid saved history");
  }
  return data.map((conversation: Conversation) => ({
    ...conversation,
    turns: conversation.turns.map((turn) => ({
      ...turn,
      state: ["pending", "checking", "generating"].includes(turn.state)
        ? "stopped"
        : turn.state,
    })),
  }));
}

export async function writeHistory(
  token: string,
  payload: object,
): Promise<void> {
  const response = await fetch("/api/v1/chat/history", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: token },
    body: JSON.stringify(payload),
  });
  if (response.status === 401) throw new SessionExpired();
  if (!response.ok) throw new Error("History could not be saved");
}
