import { useEffect, useId, useRef, useState } from "react";
import {
  activityLabel,
  currentActivity,
  stateLabel,
  type Activity,
} from "./activity";
import type { RunState } from "./history";
import { usePanel } from "./usePanel";
import { Dotm3x3_6 } from "./components/ui/dotm-3x3-6";

export default function ActivitySteps({
  activities,
  busy,
  visible,
  state,
}: {
  activities?: Activity[];
  busy: boolean;
  visible: boolean;
  state: RunState;
}) {
  const [expanded, setExpanded, mounted] = usePanel(busy);
  const [selected, setSelected] = useState<string | null>(null);
  const summary = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const id = useId();
  const selectedActivity = activities?.find((item) => item.id === selected);
  const needsAttention =
    state === "failed" ||
    activities?.some(
      (item) => !["running", "succeeded", "cancelled"].includes(item.state),
    );

  useEffect(() => {
    if (!busy && content.current?.contains(document.activeElement))
      summary.current?.focus();
    setExpanded(busy);
  }, [busy, setExpanded]);

  function depth(item: Activity) {
    let level = 0;
    while (item.parentId && level < 8) {
      const parent = activities?.find((entry) => entry.id === item.parentId);
      if (!parent) break;
      item = parent;
      level++;
    }
    return level;
  }

  return (
    <div
      className="activity"
      data-busy={busy}
      data-attention={Boolean(needsAttention)}
    >
      {busy && (
        <span className="sr-only" role="status">
          {currentActivity(activities)}
        </span>
      )}
      <button
        className="activity-summary"
        ref={summary}
        type="button"
        aria-label="View activity"
        aria-expanded={expanded}
        aria-controls={id}
        onClick={() => setExpanded(!expanded)}
      >
        {busy ? (
          <Dotm3x3_6
            animated={visible}
            size={20}
            dotSize={3}
            color="currentColor"
            ariaLabel="Preparing reply"
          />
        ) : (
          <span className="activity-mark" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
        )}
        <span className={busy ? "thinking" : "activity-caption"}>
          {busy
            ? currentActivity(activities)
            : needsAttention
              ? "Activity needs attention"
              : state === "stopped"
                ? "Activity stopped"
                : activities?.length
                  ? `${activities.length} ${activities.length === 1 ? "step" : "steps"} · Complete`
                  : "Activity details"}
        </span>
        <span className="activity-expand" aria-hidden="true">
          <svg viewBox="0 0 16 16" fill="none">
            <path
              d={expanded ? "M4 8h8" : "M4 8h8M8 4v8"}
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
            />
          </svg>
        </span>
      </button>
      <div
        id={id}
        ref={content}
        className="activity-reveal"
        data-open={expanded}
        hidden={!mounted}
        inert={!expanded}
        aria-hidden={!expanded}
      >
        <div className="activity-content">
          <div className="activity-body">
            {activities?.length ? (
              <ol
                className="activity-timeline"
                aria-label="Agent activity timeline"
              >
                {activities.map((item) => (
                  <li
                    key={item.id}
                    data-activity-id={item.id}
                    data-parent-id={item.parentId}
                    style={{ paddingInlineStart: `${depth(item) * 12}px` }}
                  >
                    <button
                      className="activity-step"
                      data-state={item.state}
                      aria-pressed={selected === item.id}
                      onClick={() =>
                        setSelected(selected === item.id ? null : item.id)
                      }
                    >
                      <span className="step-mark" aria-hidden="true">
                        {item.state === "succeeded" ? (
                          <svg viewBox="0 0 16 16" fill="none">
                            <path
                              d="m4 8 2.5 2.5L12 5"
                              stroke="currentColor"
                              strokeWidth="1.6"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          </svg>
                        ) : item.state === "running" ? (
                          <i />
                        ) : (
                          <svg viewBox="0 0 16 16" fill="none">
                            <path
                              d="M8 3.5v5"
                              stroke="currentColor"
                              strokeWidth="1.5"
                              strokeLinecap="round"
                            />
                            <circle cx="8" cy="12" r=".8" fill="currentColor" />
                          </svg>
                        )}
                      </span>
                      <span className="step-name">{activityLabel(item)}</span>
                      <span className="step-state">
                        {stateLabel[item.state]}
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="activity-empty">
                {activities === undefined ? (
                  <>
                    <strong>Activity unavailable</strong>
                    <span>Activity is unavailable for this message.</span>
                  </>
                ) : busy ? (
                  "The assistant is getting started."
                ) : (
                  "No activity received"
                )}
              </p>
            )}
            {selectedActivity && (
              <div className="step-detail">
                <strong>{activityLabel(selectedActivity)}</strong>
                <span>
                  {stateLabel[selectedActivity.state]} ·{" "}
                  {(selectedActivity.elapsedMs / 1000).toFixed(1)}s
                </span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
