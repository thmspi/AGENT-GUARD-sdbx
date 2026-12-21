import {
  memo,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
} from "react";
import {
  ArrowDownOnSquareIcon,
  ArrowRightOnRectangleIcon,
  ArrowUpIcon,
  Bars3BottomLeftIcon,
  ChevronDoubleLeftIcon,
  EllipsisHorizontalIcon,
  PencilSquareIcon,
  PlusIcon,
  Squares2X2Icon,
  StopIcon,
  TrashIcon,
  UserCircleIcon,
} from "@heroicons/react/24/outline";
import { Avatar, Style } from "@dicebear/core";
import glyphs from "@dicebear/styles/glyphs.json";
import Markdown from "react-markdown";
import { Auth, SessionExpired } from "./auth";
import { readEvents } from "./stream";
import {
  loadHistory,
  writeHistory,
  type Conversation,
  type RunState,
  type Turn,
} from "./history";
import Monitor from "./Monitor";
import { DotmSquare1 } from "./components/ui/dotm-square-1";
import { Menu } from "@base-ui/react/menu";
import { usePanel } from "./usePanel";
import AsciiWordmark from "./AsciiWordmark";
import WatercolorBackground from "./WatercolorBackground";

const greeting = "What’s on your mind?";
const avatarStyle = new Style(glyphs);
const messageLimit = 48 * 1024;
const encoder = new TextEncoder();
const greetingTimes = [
  0, 80, 145, 240, 350, 410, 510, 650, 725, 820, 970, 1040, 1100, 1210, 1290,
  1450, 1515, 1590, 1690, 1810,
];
const uid = () => crypto.randomUUID();
const fresh = (): Conversation => ({
  id: uid(),
  title: "New conversation",
  turns: [],
});

const AssistantReply = memo(function AssistantReply({
  text,
}: {
  text: string;
}) {
  return (
    <div className="assistant-markdown">
      <Markdown skipHtml disallowedElements={["img"]}>
        {text}
      </Markdown>
    </div>
  );
});

function syncTranscriptScroll(
  viewport: HTMLElement,
  followLatest = false,
): boolean {
  if (followLatest) viewport.scrollTop = viewport.scrollHeight;
  const { scrollTop, scrollHeight, clientHeight } = viewport;
  const hasMoreBelow = scrollHeight - clientHeight - scrollTop > 1;
  viewport.toggleAttribute("data-more-above", scrollTop > 1);
  viewport.toggleAttribute("data-more-below", hasMoreBelow);
  return !hasMoreBelow;
}

export default function Chat({
  auth,
  onLogout,
}: {
  auth: Auth;
  onLogout: (expired?: boolean) => void;
}) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const conversationsRef = useRef<Conversation[]>([]);
  const historyQueue = useRef<Promise<unknown>>(Promise.resolve());
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [selectedTurn, setSelectedTurn] = useState<string | null>(null);
  const [selectedStep, setSelectedStep] = useState(0);
  const [historyReady, setHistoryReady] = useState(false);
  const [identity, setIdentity] = useState<string | null>(null);
  const accountAvatar = useMemo(
    () =>
      identity ? new Avatar(avatarStyle, { seed: identity }).toString() : null,
    [identity],
  );
  const [storageNotice, setStorageNotice] = useState("");
  const [input, setInput] = useState("");
  const [renaming, setRenaming] = useState<{
    id: string;
    title: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [visible, setVisible] = useState(
    () => document.visibilityState !== "hidden",
  );
  const [status, setStatus] = useState("");
  const [sidebar, setSidebar, sidebarMounted] = usePanel(false);
  const [monitor, setMonitor, monitorMounted] = usePanel(false);
  const controller = useRef<AbortController | null>(null);
  const active = useRef<{ conversation: string; turn: string } | null>(null);
  const generation = useRef(0);
  const transcript = useRef<HTMLElement>(null);
  const transcriptContent = useRef<HTMLDivElement>(null);
  const followLatest = useRef(true);
  const composer = useRef<HTMLTextAreaElement>(null);
  const monitorTrigger = useRef<HTMLButtonElement>(null);
  const current = conversations.find((item) => item.id === currentId);
  const turn =
    current?.turns.find((item) => item.id === selectedTurn) ??
    current?.turns.at(-1);
  const excessBytes = useMemo(
    () => encoder.encode(input).length - messageLimit,
    [input],
  );
  const overLimit = excessBytes > 0;
  const message = input.trim();
  const canSend = historyReady && !busy && Boolean(message) && !overLimit;

  useEffect(() => {
    const textarea = composer.current;
    if (!textarea) return;
    const resize = () => {
      textarea.style.height = "auto";
      textarea.style.height = `${textarea.scrollHeight}px`;
    };
    resize();
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(resize);
    if (textarea.parentElement) observer?.observe(textarea.parentElement);
    return () => observer?.disconnect();
  }, [input]);

  useEffect(() => {
    let alive = true;
    const generationRef = generation;
    const controllerRef = controller;
    const abort = new AbortController();
    auth
      .token()
      .then((token) =>
        fetch("/api/v1/me", {
          headers: { Authorization: token },
          signal: abort.signal,
        }),
      )
      .then(async (response) => {
        if (response.status === 401 || response.status === 403)
          throw new SessionExpired();
        if (!response.ok) throw new Error("Identity unavailable");
        const data: unknown = await response.json();
        if (
          !data ||
          typeof data !== "object" ||
          !("id" in data) ||
          typeof data.id !== "string" ||
          !data.id
        )
          throw new Error("Invalid identity");
        if (!alive) return;
        setIdentity(data.id);
        const token = await auth.token();
        const saved = await loadHistory(token, abort.signal);
        if (!alive) return;
        conversationsRef.current = saved;
        setConversations(saved);
        setHistoryReady(true);
      })
      .catch((error: unknown) => {
        if (!alive) return;
        setHistoryReady(true);
        if (error instanceof SessionExpired) onLogout(true);
        else
          setStorageNotice(
            "History is unavailable. Your conversations will stay in this session only.",
          );
      });
    return () => {
      alive = false;
      abort.abort();
      generationRef.current++;
      controllerRef.current?.abort();
    };
  }, [auth, onLogout]);
  useEffect(() => {
    const sync = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);
  useEffect(() => {
    function dismiss(event: KeyboardEvent) {
      if (event.key === "Escape" && window.innerWidth <= 900) {
        setSidebar(false);
        setMonitor(false);
      }
    }
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [setSidebar, setMonitor]);
  useLayoutEffect(() => {
    const viewport = transcript.current;
    if (!viewport) return;
    followLatest.current = syncTranscriptScroll(viewport, followLatest.current);
  }, [currentId, current?.turns]);
  useEffect(() => {
    const viewport = transcript.current;
    const content = transcriptContent.current;
    if (!viewport || !content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      followLatest.current = syncTranscriptScroll(
        viewport,
        followLatest.current,
      );
    });
    observer.observe(viewport);
    observer.observe(content);
    return () => observer.disconnect();
  }, []);
  function update(fn: (items: Conversation[]) => Conversation[]) {
    const next = fn(conversationsRef.current);
    conversationsRef.current = next;
    setConversations(next);
  }
  function persist(payload: {
    action: string;
    [key: string]: unknown;
  }): Promise<boolean> {
    const task = historyQueue.current.then(async () => {
      try {
        const token = await auth.token();
        await writeHistory(token, payload);
        return true;
      } catch (error) {
        if (error instanceof SessionExpired) onLogout(true);
        else
          setStorageNotice(
            ["delete", "forget", "cleanup"].includes(payload.action)
              ? "Memory cleanup could not be completed. Retry from the account menu."
              : "History could not be saved. Changes may be lost when you leave this page.",
          );
        return false;
      }
    });
    historyQueue.current = task;
    return task;
  }
  function persistTurn(conversationId: string, turnId: string) {
    const conversation = conversationsRef.current.find(
      (entry) => entry.id === conversationId,
    );
    const turn = conversation?.turns.find((entry) => entry.id === turnId);
    if (!conversation || !turn) return Promise.resolve(false);
    return persist({
      action: "save",
      conversation: { id: conversation.id, title: conversation.title },
      turn: { ...turn },
    });
  }
  function changeTurn(
    conversationId: string,
    turnId: string,
    fn: (item: Turn) => Turn,
  ) {
    update((items) =>
      items.map((item) =>
        item.id === conversationId
          ? {
              ...item,
              turns: item.turns.map((t) => (t.id === turnId ? fn(t) : t)),
            }
          : item,
      ),
    );
  }
  function finishRename() {
    if (!renaming) return;
    const title = renaming.title.trim();
    if (title)
      update((items) =>
        items.map((item) =>
          item.id === renaming.id ? { ...item, title } : item,
        ),
      );
    if (title) void persist({ action: "rename", id: renaming.id, title });
    setRenaming(null);
  }
  function stop(showStatus = true) {
    generation.current++;
    controller.current?.abort();
    controller.current = null;
    if (active.current) {
      const { conversation, turn: turnId } = active.current;
      changeTurn(conversation, turnId, (item) => ({
        ...item,
        state: "stopped",
      }));
      void persistTurn(conversation, turnId);
      active.current = null;
    }
    setBusy(false);
    if (showStatus) setStatus("Generation stopped.");
  }
  function closeMonitor() {
    setMonitor(false);
    requestAnimationFrame(() => monitorTrigger.current?.focus());
  }
  function switchConversation(id: string | null) {
    stop(false);
    followLatest.current = true;
    setCurrentId(id);
    setSelectedTurn(null);
    setSelectedStep(0);
    setInput("");
    setStatus("");
    if (window.innerWidth <= 900) setSidebar(false);
    composer.current?.focus();
  }
  async function send(event: FormEvent) {
    event.preventDefault();
    if (!canSend) return;
    const conversation = current ?? fresh();
    const turnId = uid();
    const item: Turn = {
      id: turnId,
      prompt: message,
      reply: "",
      state: "pending",
      stage: 0,
      createdAt: Date.now(),
    };
    const id = ++generation.current;
    const abort = new AbortController();
    controller.current = abort;
    active.current = { conversation: conversation.id, turn: turnId };
    followLatest.current = true;
    update((items) =>
      current
        ? items.map((entry) =>
            entry.id === conversation.id
              ? { ...entry, turns: [...entry.turns, item] }
              : entry,
          )
        : [
            {
              ...conversation,
              title: [...message].slice(0, 48).join(""),
              turns: [item],
            },
            ...items,
          ],
    );
    setCurrentId(conversation.id);
    setSelectedTurn(turnId);
    setSelectedStep(0);
    setInput("");
    setBusy(true);
    setStatus("Preparing a reply…");
    const setState = (state: RunState) =>
      changeTurn(conversation.id, turnId, (entry) => ({
        ...entry,
        state,
        stage:
          state === "checking"
            ? 1
            : state === "generating"
              ? 2
              : state === "complete"
                ? 3
                : entry.stage,
      }));
    try {
      const saved = await persistTurn(conversation.id, turnId);
      if (id !== generation.current) return;
      if (!saved) throw new Error("History could not be saved");
      const token = await auth.token();
      if (id !== generation.current) return;
      setState("checking");
      const response = await fetch("/api/v1/chat/messages/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: token },
        body: JSON.stringify({ message, conversationId: conversation.id }),
        signal: abort.signal,
      });
      if (response.status === 401) throw new SessionExpired();
      if (
        !response.ok ||
        !response.body ||
        !response.headers.get("content-type")?.includes("text/event-stream")
      )
        throw new Error("Request failed");
      setState("generating");
      await readEvents(response.body, (text) => {
        if (id !== generation.current) return;
        setStatus("Receiving reply…");
        changeTurn(conversation.id, turnId, (entry) => ({
          ...entry,
          reply: entry.reply + text,
          stage: 3,
        }));
      });
      if (id === generation.current) {
        setState("complete");
        await persistTurn(conversation.id, turnId);
        if (id === generation.current) setStatus("");
      }
    } catch (error) {
      if (id !== generation.current) return;
      setState("failed");
      void persistTurn(conversation.id, turnId);
      if (error instanceof SessionExpired) onLogout(true);
      else setStatus("Response interrupted. Please try again.");
    } finally {
      if (id === generation.current) {
        setBusy(false);
        active.current = null;
        controller.current = null;
        composer.current?.focus();
      }
    }
  }
  return (
    <div className="workspace">
      {sidebarMounted && (
        <>
          <button
            className="scrim sidebar-scrim"
            data-open={sidebar}
            inert={!sidebar}
            aria-label="Close sidebar"
            onClick={() => setSidebar(false)}
          />
          <div className="panel-slot sidebar-slot" data-open={sidebar}>
            <aside
              className="sidebar"
              data-open={sidebar}
              inert={!sidebar}
              aria-hidden={!sidebar}
              aria-label="Conversation history"
            >
              <div className="sidebar-top">
                <a
                  href="/"
                  className="sidebar-brand"
                  aria-label="AGENT-GUARD home"
                >
                  <AsciiWordmark className="ascii-wordmark sidebar-ascii" />
                </a>
                <button
                  className="icon-button"
                  title="Close sidebar"
                  aria-label="Close sidebar"
                  onClick={() => setSidebar(false)}
                >
                  <ChevronDoubleLeftIcon />
                </button>
              </div>
              <button
                className="new-chat"
                aria-label="New conversation"
                onClick={() => switchConversation(null)}
              >
                <PlusIcon />
                <span>New chat</span>
              </button>
              <div className="history-heading">YOUR CONVERSATIONS</div>
              <nav className="history-list" aria-label="Conversations">
                {conversations.length ? (
                  conversations.map((entry) => (
                    <div
                      className={`history-row ${currentId === entry.id ? "active" : ""}`}
                      key={entry.id}
                    >
                      {renaming?.id === entry.id ? (
                        <input
                          className="history-rename"
                          aria-label="Conversation name"
                          value={renaming.title}
                          autoFocus
                          maxLength={100}
                          onFocus={(event) => event.currentTarget.select()}
                          onChange={(event) =>
                            setRenaming({
                              id: entry.id,
                              title: event.target.value,
                            })
                          }
                          onBlur={finishRename}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") {
                              event.preventDefault();
                              finishRename();
                            } else if (event.key === "Escape") {
                              event.stopPropagation();
                              setRenaming(null);
                            }
                          }}
                        />
                      ) : (
                        <>
                          <button
                            className="history-item"
                            onClick={() => switchConversation(entry.id)}
                            aria-current={
                              currentId === entry.id ? "page" : undefined
                            }
                          >
                            <span>{entry.title}</span>
                          </button>
                          <Menu.Root>
                            <Menu.Trigger
                              className="icon-button conversation-menu-trigger"
                              aria-label={`Actions for ${entry.title}`}
                              title="Conversation actions"
                            >
                              <EllipsisHorizontalIcon />
                            </Menu.Trigger>
                            <Menu.Portal>
                              <Menu.Positioner
                                className="conversation-menu-positioner"
                                sideOffset={4}
                                align="end"
                              >
                                <Menu.Popup className="conversation-menu">
                                  <Menu.Item
                                    className="conversation-menu-item rename-menu-item"
                                    onClick={() =>
                                      setRenaming({
                                        id: entry.id,
                                        title: entry.title,
                                      })
                                    }
                                  >
                                    <PencilSquareIcon />
                                    Rename
                                  </Menu.Item>
                                  <Menu.Item
                                    className="conversation-menu-item"
                                    onClick={() => {
                                      if (currentId === entry.id)
                                        switchConversation(null);
                                      void persist({
                                        action: "delete",
                                        id: entry.id,
                                      }).then((saved) => {
                                        if (!saved) return;
                                        update((items) =>
                                          items.filter(
                                            (c) => c.id !== entry.id,
                                          ),
                                        );
                                        setStorageNotice(
                                          "Conversation deleted. Delayed memory extraction may require another cleanup. Shared facts and preferences remain until you forget learned memory.",
                                        );
                                      });
                                    }}
                                  >
                                    <TrashIcon />
                                    Delete
                                  </Menu.Item>
                                </Menu.Popup>
                              </Menu.Positioner>
                            </Menu.Portal>
                          </Menu.Root>
                        </>
                      )}
                    </div>
                  ))
                ) : (
                  <p className="history-empty">
                    Your conversations will appear here.
                  </p>
                )}
              </nav>
              <div className="sidebar-footer">
                <span>
                  Workspace<small>History expires after 365 days</small>
                </span>
                <Menu.Root>
                  <Menu.Trigger
                    className="account-trigger"
                    aria-label="Account menu"
                    title="Account menu"
                  >
                    {accountAvatar ? (
                      <span
                        aria-hidden="true"
                        dangerouslySetInnerHTML={{ __html: accountAvatar }}
                      />
                    ) : (
                      <UserCircleIcon aria-hidden="true" />
                    )}
                  </Menu.Trigger>
                  <Menu.Portal>
                    <Menu.Positioner
                      className="conversation-menu-positioner"
                      side="top"
                      align="end"
                      sideOffset={8}
                    >
                      <Menu.Popup className="conversation-menu">
                        <Menu.Item
                          className="conversation-menu-item"
                          onClick={() => {
                            if (
                              !window.confirm(
                                "Forget learned facts, preferences, summaries and short-term recall? Your conversation history will remain until it expires or you delete it.",
                              )
                            )
                              return;
                            stop(false);
                            void persist({ action: "forget" }).then((saved) => {
                              if (saved)
                                setStorageNotice(
                                  "Learned memory reset. You can retry cleanup after delayed extraction finishes.",
                                );
                            });
                          }}
                        >
                          <TrashIcon />
                          Forget learned memory
                        </Menu.Item>
                        <Menu.Item
                          className="conversation-menu-item"
                          onClick={() => {
                            void persist({ action: "cleanup" }).then(
                              (saved) => {
                                if (saved)
                                  setStorageNotice(
                                    "Memory cleanup retried. Repeat after seven days if extraction was still pending.",
                                  );
                              },
                            );
                          }}
                        >
                          Retry memory cleanup
                        </Menu.Item>
                        <Menu.Item
                          className="conversation-menu-item"
                          onClick={() => {
                            stop(false);
                            onLogout();
                          }}
                        >
                          <ArrowRightOnRectangleIcon />
                          Log out
                        </Menu.Item>
                      </Menu.Popup>
                    </Menu.Positioner>
                  </Menu.Portal>
                </Menu.Root>
              </div>
            </aside>
          </div>
        </>
      )}
      <main className="chat-main">
        <WatercolorBackground />
        <div className="workspace-header">
          <div className="header-left">
            {!sidebar && (
              <button
                className="icon-button"
                aria-label="Open sidebar"
                title="Open sidebar"
                onClick={() => {
                  setSidebar(true);
                  if (window.innerWidth <= 900) setMonitor(false);
                }}
              >
                <Bars3BottomLeftIcon />
              </button>
            )}
            <span className="header-title">
              {current?.title ?? "New conversation"}
            </span>
          </div>
          {!monitor && (
            <button
              ref={monitorTrigger}
              className="monitor-toggle"
              aria-label="Open prompt monitor"
              aria-expanded={false}
              title="Open prompt monitor"
              onClick={() => {
                setMonitor(true);
                if (window.innerWidth <= 900) setSidebar(false);
              }}
            >
              <Squares2X2Icon />
              <span>Prompt monitor</span>
            </button>
          )}
        </div>
        <section
          className={`conversation ${current?.turns.length ? "" : "empty"}`}
          aria-label="Conversation"
          ref={transcript}
          onScroll={(event) => {
            followLatest.current = syncTranscriptScroll(event.currentTarget);
          }}
        >
          <div className="conversation-content" ref={transcriptContent}>
            {current?.turns.length ? (
              current.turns.map((entry) => (
                <div className="turn" key={entry.id}>
                  <article className="message user">
                    <h2>You</h2>
                    <p>{entry.prompt}</p>
                  </article>
                  <article className="message assistant">
                    <h2 className="response-label">Response</h2>
                    {entry.reply ? (
                      <AssistantReply text={entry.reply} />
                    ) : busy && active.current?.turn === entry.id ? (
                      <div className="thinking">
                        <DotmSquare1
                          animated={visible}
                          size={26}
                          dotSize={3}
                          color="#e88c8e"
                          ariaLabel="Preparing reply"
                        />
                        <span>Preparing a reply</span>
                      </div>
                    ) : (
                      <p className="muted-reply">
                        {entry.state === "stopped"
                          ? "Generation stopped."
                          : "No reply received."}
                      </p>
                    )}
                    <button
                      className="inspect-turn"
                      onClick={() => {
                        setSelectedTurn(entry.id);
                        setSelectedStep(0);
                        setMonitor(true);
                        if (window.innerWidth <= 900) setSidebar(false);
                      }}
                    >
                      <Squares2X2Icon /> View simulated flow
                    </button>
                  </article>
                </div>
              ))
            ) : (
              <div className="empty-copy">
                <h1 aria-label={greeting}>
                  <span aria-hidden="true">
                    {Array.from(greeting, (character, index) => (
                      <span
                        className="greeting-character"
                        key={index}
                        style={
                          {
                            "--typed-at": `${greetingTimes[index]}ms`,
                            "--until-next": `${(greetingTimes[index + 1] ?? greetingTimes[index]) - greetingTimes[index]}ms`,
                          } as CSSProperties
                        }
                      >
                        {character}
                      </span>
                    ))}
                  </span>
                </h1>
                <p>Ask anything to explore the workspace.</p>
              </div>
            )}
          </div>
        </section>
        <div className="composer-area">
          {storageNotice && (
            <p className="storage-notice" role="status">
              <ArrowDownOnSquareIcon />
              {storageNotice}
            </p>
          )}
          <p className="stream-status" role="status">
            {status}
          </p>
          {overLimit && (
            <p
              className="message-limit-warning"
              id="message-limit"
              role="alert"
            >
              Remove {excessBytes.toLocaleString()}{" "}
              {excessBytes === 1 ? "byte" : "bytes"} to send your message.
            </p>
          )}
          <form className="composer" onSubmit={send}>
            <label className="sr-only" htmlFor="message">
              Your message
            </label>
            <textarea
              id="message"
              ref={composer}
              placeholder="Message AGENT-GUARD…"
              value={input}
              aria-invalid={overLimit || undefined}
              aria-describedby={overLimit ? "message-limit" : undefined}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  if (canSend) e.currentTarget.form?.requestSubmit();
                }
              }}
              rows={1}
            />
            <div className="composer-toolbar">
              <div className="composer-actions">
                <span className="composer-caption">No agent connected</span>
                {busy ? (
                  <button
                    type="button"
                    className="send-button"
                    onClick={() => stop()}
                    aria-label="Stop generation"
                    title="Stop generation"
                  >
                    <StopIcon />
                  </button>
                ) : (
                  <button
                    className="send-button"
                    aria-label="Send message"
                    title="Send message"
                    disabled={!canSend}
                  >
                    <ArrowUpIcon />
                  </button>
                )}
              </div>
            </div>
          </form>
          <p className="privacy-note">
            History is saved to your account. Each reply uses only your latest
            message.
          </p>
        </div>
      </main>
      {monitorMounted && (
        <>
          <button
            className="scrim monitor-scrim"
            data-open={monitor}
            inert={!monitor}
            aria-label="Close monitor overlay"
            onClick={closeMonitor}
          />
          <div className="panel-slot monitor-slot" data-open={monitor}>
            <Monitor
              open={monitor}
              turn={turn}
              selected={selectedStep}
              onSelect={setSelectedStep}
              onClose={closeMonitor}
            />
          </div>
        </>
      )}
      {!sidebar && (
        <button
          className="mobile-new icon-button"
          aria-label="New conversation"
          title="New conversation"
          onClick={() => switchConversation(null)}
        >
          <PlusIcon />
        </button>
      )}
    </div>
  );
}
