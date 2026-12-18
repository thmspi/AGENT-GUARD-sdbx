import {
  ArrowRightIcon,
  CheckIcon,
  MinusIcon,
  XMarkIcon,
} from "@heroicons/react/24/outline";
import type { RunState, Turn } from "./history";

const steps = [
  {
    name: "Prompt received",
    detail: "The submitted prompt enters this simulated flow.",
  },
  {
    name: "Safety checks",
    detail:
      "Illustrative checks only. No guardrail or policy validation is connected.",
  },
  {
    name: "Agent activity",
    detail: "Illustrative agent activity. No agent or tools are connected.",
  },
  { name: "Response", detail: "A placeholder reply is streamed." },
];
function stage(index: number, state: RunState, phase: number) {
  const current = state === "complete" ? 4 : phase;
  if (state === "stopped" || state === "failed")
    return index < current ? "complete" : index === current ? state : "pending";
  return index < current
    ? "complete"
    : index === current
      ? "active"
      : "pending";
}
export default function Monitor({
  open,
  turn,
  selected,
  onSelect,
  onClose,
}: {
  open: boolean;
  turn?: Turn;
  selected: number;
  onSelect: (index: number) => void;
  onClose: () => void;
}) {
  return (
    <aside
      className="monitor"
      data-open={open}
      inert={!open}
      aria-hidden={!open}
      aria-label="Prompt monitor"
    >
      <div className="panel-heading">
        <div>
          <h2>Prompt monitor</h2>
          <p>Simulated activity</p>
        </div>
        <button
          autoFocus
          className="icon-button close-panel"
          aria-label="Close prompt monitor"
          title="Close prompt monitor"
          onClick={onClose}
        >
          <XMarkIcon />
        </button>
      </div>
      {turn ? (
        <>
          <div className="monitor-intro">
            A preview of how a prompt could move through AGENT-GUARD. Checks and
            agent activity are simulated.
          </div>
          <div className="flow" aria-label="Simulated prompt stages">
            {steps.map((step, index) => {
              const status = stage(index, turn.state, turn.stage);
              return (
                <button
                  key={step.name}
                  className={`flow-step ${status} ${selected === index ? "selected" : ""}`}
                  onClick={() => onSelect(index)}
                  aria-pressed={selected === index}
                >
                  <span className="flow-symbol">
                    {status === "complete" ? (
                      <CheckIcon />
                    ) : status === "active" ? (
                      <ArrowRightIcon />
                    ) : status === "pending" ? (
                      <MinusIcon />
                    ) : (
                      <XMarkIcon />
                    )}
                  </span>
                  <span>
                    <strong>{step.name}</strong>
                    <small>
                      {status === "complete"
                        ? "Complete"
                        : status === "active"
                          ? "In progress"
                          : status === "failed"
                            ? "Interrupted"
                            : status === "stopped"
                              ? "Stopped"
                              : "Waiting"}
                    </small>
                  </span>
                </button>
              );
            })}
          </div>
          <div className="step-detail">
            <span>STEP DETAILS</span>
            <h3>{steps[selected].name}</h3>
            <p>{steps[selected].detail}</p>
          </div>
        </>
      ) : (
        <div className="monitor-empty">
          <h3>See the process unfold.</h3>
          <p>Send a message to explore a simulated prompt flow.</p>
        </div>
      )}
    </aside>
  );
}
