import { useEffect, useState } from "react";
import { post } from "./api";

type Pasted = {
  is_plan: boolean;
  steps: { title: string; paths: string[]; needs: number[] }[];
  decisions: string[];
  questions: string[];
};

/** What the text would become as a plan, or null when it is none. */
export function usePasted(text: string): Pasted | null {
  const [found, setFound] = useState<{ text: string; plan: Pasted } | null>(null);
  const maybe = text.includes("\n") || /\(1\).*\(2\)/s.test(text);
  useEffect(() => {
    if (!maybe || !text.trim()) return;
    let old = false;
    const timer = window.setTimeout(() => {
      post<Pasted>("plan", { text }).then(
        (plan) => !old && setFound({ text, plan }),
        () => !old && setFound(null),
      );
    }, 200);
    return () => {
      old = true;
      window.clearTimeout(timer);
    };
  }, [text, maybe]);
  // While the person goes on typing, the last answer stays, so that nothing jumps.
  return maybe && text.trim() && found?.plan.is_plan ? found.plan : null;
}

const count = (n: number, word: string) => (n ? [`${n} ${word}${n === 1 ? "" : "s"}`] : []);

/** Asks whether the text is a plan, showing the boxes it would become. */
export function PlanOffer(props: {
  plan: Pasted;
  use: boolean;
  onUse: (use: boolean) => void;
}) {
  const { plan } = props;
  const what = [
    ...count(plan.steps.length, "step"),
    ...count(plan.decisions.length, "decision"),
    ...count(plan.questions.length, "question"),
  ];
  return (
    <div className="pasted" role="group" aria-label="Your plan">
      <label className="pick">
        <input
          type="checkbox"
          checked={props.use}
          onChange={(event) => props.onUse(event.target.checked)}
        />
        <span>
          Use this as the plan <span className="dim">({what.join(", ")})</span>
        </span>
      </label>
      {props.use && (
        <ol>
          {plan.steps.map((step, index) => (
            <li key={index}>
              {step.title}{" "}
              <span className="dim">
                {step.needs.length ? `after ${step.needs.map((n) => n + 1).join(", ")}` : ""}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
