import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  ArrowDownOnSquareIcon,
  ArrowRightOnRectangleIcon,
  ArrowUpIcon,
  EllipsisHorizontalIcon,
  PencilSquareIcon,
  PlusIcon,
  StopIcon,
  TrashIcon,
  UserIcon,
} from "@heroicons/react/20/solid";
import { Avatar, Style } from "@dicebear/core";
import glyphs from "@dicebear/styles/glyphs.json";
import Markdown from "react-markdown";
import { Auth, SessionExpired } from "./auth";
import { RateLimited, ResponseError, readEvents } from "./stream";
import {
  loadHistory,
  writeHistory,
  type Conversation,
  type RunState,
  type Turn,
} from "./history";
import ActivitySteps from "./ActivitySteps";
import PanelIcon from "./components/PanelIcon";
import MetalStar from "./components/MetalStar";
import { Menu } from "@base-ui/react/menu";
import { FloatingMenu } from "./components/FloatingMenu";
import { usePanel } from "./usePanel";

const greeting = "Start with a question";
const avatarStyle = new Style(glyphs);
const messageLimit = 48 * 1024;
const encoder = new TextEncoder();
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
  function finishActivities(
    conversation: string,
    turn: string,
    state: "cancelled" | "failed",
  ) {
    changeTurn(conversation, turn, (item) => ({
      ...item,
      activity: item.activity?.map((entry) =>
        entry.state === "running" ? { ...entry, state } : entry,
      ),
    }));
  }
  const [historyReady, setHistoryReady] = useState(false);
  const [identity, setIdentity] = useState<string | null>(null);

  // Use SVG presentation attributes so generated masks respect the CSP.
  const accountAvatar = useMemo(
    () =>
      identity
        ? new Avatar(avatarStyle, { seed: identity })
            .toString()
            .replaceAll('style="mask-type:alpha"', 'mask-type="alpha"')
        : null,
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
  const [compact, setCompact] = useState(() => window.innerWidth <= 900);
  const [sidebar, setSidebar, sidebarMounted] = usePanel(
    window.innerWidth > 900,
  );
  const sidebarRef = useRef<HTMLElement>(null);
  const sidebarTrigger = useRef<HTMLButtonElement>(null);
  const closeSidebar = useCallback(() => {
    setSidebar(false);
  }, [setSidebar]);
  const wasSidebarOpen = useRef(sidebar);
  useLayoutEffect(() => {
    if (wasSidebarOpen.current && !sidebar) sidebarTrigger.current?.focus();
    wasSidebarOpen.current = sidebar;
  }, [sidebar]);
  const controller = useRef<AbortController | null>(null);
  const active = useRef<{ conversation: string; turn: string } | null>(null);
  const generation = useRef(0);
  const transcript = useRef<HTMLElement>(null);
  const transcriptContent = useRef<HTMLDivElement>(null);
  const followLatest = useRef(true);
  const composer = useRef<HTMLTextAreaElement>(null);
  const current = conversations.find((item) => item.id === currentId);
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
    const query = window.matchMedia("(max-width: 900px)");
    const resize = () => {
      setCompact(query.matches);
      setSidebar(!query.matches);
    };
    query.addEventListener("change", resize);
    return () => query.removeEventListener("change", resize);
  }, [setSidebar]);
  useEffect(() => {
    if (!sidebar || !compact) return;
    const panel = sidebarRef.current;
    panel?.querySelector<HTMLButtonElement>("button")?.focus();
    function dismiss(event: KeyboardEvent) {
      if (event.key === "Escape") {
        closeSidebar();
      }
      if (event.key === "Tab") {
        const controls = panel?.querySelectorAll<HTMLElement>(
          "a[href], button, input",
        );
        const first = controls?.[0];
        const last = controls?.[controls.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    }
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [compact, sidebar, closeSidebar]);
  useEffect(() => {
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    const cancelMotion = () => {
      if (!preference.matches) return;
      transcript.current
        ?.closest(".chat-main")
        ?.querySelectorAll<HTMLElement>(
          ".header-left, .conversation-content, .composer-area",
        )
        .forEach((element) =>
          element.getAnimations?.().forEach((animation) => animation.cancel()),
        );
    };
    preference.addEventListener("change", cancelMotion);
    return () => preference.removeEventListener("change", cancelMotion);
  }, []);
  const previousPositions = useRef<number[]>([]);
  useLayoutEffect(() => {
    const main = transcript.current?.closest(".chat-main");
    const elements = main?.querySelectorAll<HTMLElement>(
      ".header-left, .conversation-content, .composer-area",
    );
    if (!elements) return;
    const reduce = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    elements.forEach((element, index) => {
      const transform = getComputedStyle(element).transform;
      const translated =
        !transform || transform === "none"
          ? 0
          : new DOMMatrixReadOnly(transform).m41;
      const left = element.getBoundingClientRect().left - translated;
      const previous = previousPositions.current[index];
      previousPositions.current[index] = left;
      element.getAnimations?.().forEach((animation) => animation.cancel());
      if (compact || reduce || previous === undefined || !element.animate)
        return;
      const distance = previous - left + translated;
      if (distance)
        element.animate(
          [
            { transform: `translateX(${distance}px)` },
            { transform: "translateX(0)" },
          ],
          { duration: 280, easing: "cubic-bezier(0.23, 1, 0.32, 1)" },
        );
    });
  }, [sidebar, compact]);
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
    const sessionGeneration = auth.sessionGeneration;
    const task = historyQueue.current.then(async () => {
      if (auth.sessionGeneration !== sessionGeneration) return false;
      try {
        const token = await auth.token();
        if (auth.sessionGeneration !== sessionGeneration) return false;
        await writeHistory(token, payload);
        return true;
      } catch (error) {
        if (auth.sessionGeneration !== sessionGeneration) return false;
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
  function stop() {
    generation.current++;
    controller.current?.abort();
    controller.current = null;
    if (active.current) {
      const { conversation, turn: turnId } = active.current;
      finishActivities(conversation, turnId, "cancelled");
      changeTurn(conversation, turnId, (item) => ({
        ...item,
        state: "stopped",
      }));
      void persistTurn(conversation, turnId);
      active.current = null;
    }
    setBusy(false);
    setStatus("");
  }
  function switchConversation(id: string | null) {
    stop();
    followLatest.current = true;
    setCurrentId(id);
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
      activity: [],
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
    setInput("");
    setBusy(true);
    setStatus("");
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
      await readEvents(
        response.body,
        (text) => {
          if (id !== generation.current) return;
          changeTurn(conversation.id, turnId, (entry) => ({
            ...entry,
            reply: entry.reply + text,
            stage: 3,
          }));
        },
        (value) => {
          if (id !== generation.current) return;
          changeTurn(conversation.id, turnId, (entry) => {
            const entries = entry.activity ?? [];
            return {
              ...entry,
              activity: entries.some((item) => item.id === value.id)
                ? entries.map((item) => (item.id === value.id ? value : item))
                : [...entries, value],
            };
          });
        },
      );
      if (id === generation.current) {
        setState("complete");
        await persistTurn(conversation.id, turnId);
        if (id === generation.current) setStatus("");
      }
    } catch (error) {
      if (id !== generation.current) return;
      finishActivities(conversation.id, turnId, "failed");
      setState("failed");
      void persistTurn(conversation.id, turnId);
      if (error instanceof SessionExpired) onLogout(true);
      else if (error instanceof RateLimited)
        setStatus("Too many requests. Please try again later.");
      else if (error instanceof ResponseError) setStatus(error.message);
      else setStatus("Response interrupted. Please try again.");
    } finally {
      if (id === generation.current) {
        setBusy(false);
        active.current = null;
        controller.current = null;
        if (
          document.activeElement === document.body ||
          document.activeElement?.closest(".composer")
        )
          composer.current?.focus();
      }
    }
  }
  return (
    <div className="workspace" data-sidebar={sidebar}>
      {sidebarMounted && (
        <>
          <button
            className="scrim sidebar-scrim"
            data-open={sidebar}
            inert={!sidebar}
            aria-label="Close sidebar"
            onClick={closeSidebar}
          />
          <div className="panel-slot sidebar-slot" data-open={sidebar}>
            <aside
              ref={sidebarRef}
              id="conversation-history"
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
                  aria-label="Agent-Guard home"
                >
                  <MetalStar className="brand-mark" static />
                  Agent<span>-Guard</span>
                </a>
                <button
                  className="icon-button"
                  title="Close sidebar"
                  aria-label="Close sidebar"
                  onClick={closeSidebar}
                >
                  <PanelIcon open />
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
              <div className="history-heading">Conversations</div>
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
                          <FloatingMenu
                            trigger={<EllipsisHorizontalIcon />}
                            triggerClassName="icon-button conversation-menu-trigger"
                            label={`Actions for ${entry.title}`}
                          >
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
                                    items.filter((c) => c.id !== entry.id),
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
                          </FloatingMenu>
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
                <FloatingMenu
                  label="Account menu"
                  side="top"
                  triggerClassName="account-trigger"
                  trigger={
                    accountAvatar ? (
                      <span
                        aria-hidden="true"
                        dangerouslySetInnerHTML={{ __html: accountAvatar }}
                      />
                    ) : (
                      <UserIcon aria-hidden="true" />
                    )
                  }
                >
                  <Menu.Group>
                    <Menu.GroupLabel className="account-disclosure">
                      History is saved to your account. Approved exchanges can
                      inform future replies.
                    </Menu.GroupLabel>
                    <Menu.Item
                      className="conversation-menu-item"
                      onClick={() => {
                        if (
                          !window.confirm(
                            "Forget learned facts, preferences, summaries and short-term recall? Your conversation history will remain until it expires or you delete it.",
                          )
                        )
                          return;
                        stop();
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
                        void persist({ action: "cleanup" }).then((saved) => {
                          if (saved)
                            setStorageNotice(
                              "Memory cleanup retried. Repeat after seven days if extraction was still pending.",
                            );
                        });
                      }}
                    >
                      Retry memory cleanup
                    </Menu.Item>
                    <Menu.Item
                      className="conversation-menu-item"
                      onClick={() => {
                        stop();
                        onLogout();
                      }}
                    >
                      <ArrowRightOnRectangleIcon />
                      Log out
                    </Menu.Item>
                  </Menu.Group>
                </FloatingMenu>
              </div>
            </aside>
          </div>
        </>
      )}
      <main className="chat-main" inert={compact && sidebar}>
        <div className="workspace-header">
          <div className="header-left">
            <button
              ref={sidebarTrigger}
              className="icon-button sidebar-open"
              hidden={sidebar && !compact}
              aria-label="Open sidebar"
              aria-expanded={sidebar}
              aria-controls="conversation-history"
              title="Open sidebar"
              onClick={() => setSidebar(true)}
            >
              <PanelIcon open={false} />
            </button>
            <span className="header-title">
              {current?.title ?? "New conversation"}
            </span>
          </div>
          <button
            className="icon-button header-new"
            hidden={sidebar}
            aria-label="New conversation"
            title="New conversation"
            onClick={() => switchConversation(null)}
          >
            <PencilSquareIcon />
          </button>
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
            <div className="empty-copy" hidden={Boolean(current?.turns.length)}>
              <MetalStar
                className="empty-emblem"
                paused={Boolean(current?.turns.length)}
              />
              <h1>{greeting}</h1>
            </div>
            {current?.turns.map((entry) => (
              <div className="turn" key={entry.id}>
                <article className="message user">
                  <h2>You</h2>
                  <p>{entry.prompt}</p>
                </article>
                <article className="message assistant">
                  <h2 className="response-label">Response</h2>
                  <ActivitySteps
                    activities={entry.activity}
                    busy={busy && active.current?.turn === entry.id}
                    visible={visible}
                    state={entry.state}
                  />
                  {entry.reply ? (
                    <AssistantReply text={entry.reply} />
                  ) : !(busy && active.current?.turn === entry.id) ? (
                    <p className="muted-reply">
                      {entry.state === "stopped"
                        ? "Generation stopped."
                        : "No reply received."}
                    </p>
                  ) : null}
                </article>
              </div>
            ))}
          </div>
        </section>
        <div className="composer-area">
          {storageNotice && (
            <p className="storage-notice" role="status">
              <ArrowDownOnSquareIcon />
              {storageNotice}
            </p>
          )}
          {status && (
            <p className="stream-status" role="status">
              {status}
            </p>
          )}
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
          <form
            className="composer"
            onSubmit={send}
            onClick={(e) => {
              if (!(e.target as Element).closest("button, textarea"))
                composer.current?.focus();
            }}
          >
            <label className="sr-only" htmlFor="message">
              Your message
            </label>
            <textarea
              id="message"
              ref={composer}
              placeholder="Ask a question, explore an idea…"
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
        </div>
      </main>
    </div>
  );
}
