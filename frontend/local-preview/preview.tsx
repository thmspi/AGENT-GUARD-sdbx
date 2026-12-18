import React from "react";
import { createRoot } from "react-dom/client";
import { App } from "../src/App";
import "../src/style.css";
import type { Auth } from "../src/auth";
const originalFetch = window.fetch;
const history: { id: string; title: string; turns: { id: string }[] }[] = [];
window.fetch = async (input, init) => {
  if (input === "/api/v1/me") return Response.json({ id: "local-preview" });
  if (input === "/api/v1/chat/history") {
    if (init?.method === "POST") {
      const data = JSON.parse(String(init.body));
      const entry = history.find(
        (item) => item.id === (data.conversation?.id ?? data.id),
      );
      if (data.action === "save") {
        const conversation = entry ?? { ...data.conversation, turns: [] };
        if (!entry) history.unshift(conversation);
        const index = conversation.turns.findIndex(
          (turn: { id: string }) => turn.id === data.turn.id,
        );
        if (index < 0) conversation.turns.push(data.turn);
        else conversation.turns[index] = data.turn;
      } else if (data.action === "rename" && entry) entry.title = data.title;
      else if (data.action === "delete" && entry)
        history.splice(history.indexOf(entry), 1);
      return Response.json({ ok: true });
    }
    return Response.json(history);
  }
  if (input === "/api/v1/chat/messages/stream") {
    const encoder = new TextEncoder();
    const text =
      "This is a simulated response. The agent and monitoring stages are not connected yet.";
    let index = 0;
    return new Response(
      new ReadableStream({
        async pull(controller) {
          if (init?.signal?.aborted) {
            controller.close();
            return;
          }
          if (index >= text.length) {
            controller.enqueue(
              encoder.encode('event: done\ndata: {"demo":true}\n\n'),
            );
            controller.close();
            return;
          }
          await new Promise((resolve) => setTimeout(resolve, 35));
          controller.enqueue(
            encoder.encode(
              `event: delta\ndata: ${JSON.stringify({ text: text.slice(index, (index += 4)) })}\n\n`,
            ),
          );
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  }
  return originalFetch(input, init);
};
let signedIn =
  new URLSearchParams(window.location.search).get("view") === "chat";
const auth = {
  token: async () => {
    if (!signedIn) throw new Error("Signed out");
    return "local-preview";
  },
  login: async () => {
    signedIn = true;
    return "ready";
  },
  reset: async () => {},
  confirmReset: async () => {},
  replacePassword: async () => {
    signedIn = true;
  },
  logout: () => {
    signedIn = false;
  },
} as unknown as Auth;
createRoot(document.getElementById("root")!).render(<App auth={auth} />);
