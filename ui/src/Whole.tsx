import { useEffect, useState } from "react";
import { get, useAction } from "./api";
import { CodeDiff } from "./Code";
import { Dialog, Problem } from "./Dialog";
import type { FileChange, Task } from "./types";

function summary(task: Task): string {
  const done = task.steps.filter((step) => step.type === "code" && step.written);
  const decided = task.steps.filter((step) => step.type === "decision" && step.answer);
  return [
    task.title,
    "",
    ...done.map((step) => `- ${step.title}`),
    ...(decided.length ? ["", "Decisions:"] : []),
    ...decided.map((step) => `- ${step.title}: ${step.answer}`),
  ].join("\n");
}

/** Everything that would be applied, by file. */
export function Whole({ task, onClose }: { task: Task; onClose: () => void }) {
  const [files, setFiles] = useState<FileChange[] | null>(null);
  const [copied, setCopied] = useState(false);
  const { error, run } = useAction();
  useEffect(() => {
    void run(async () => {
      setFiles((await get<{ files: FileChange[] }>(`tasks/${task.id}/whole`)).files);
    });
  }, [task.id, task.seq]);
  const check = task.steps.find((step) => step.id === "check");
  return (
    <Dialog title="The whole change" onClose={onClose} wide>
      <p className={check?.result === "failed" ? "bad" : "dim"}>
        {!task.check
          ? "No check command is set."
          : task.saved === "ready"
            ? "The whole change was built and passed."
            : "Shown is the last version that passed its check."}
      </p>
      {files?.length === 0 && <p>Nothing has changed yet.</p>}
      {files?.map((file) => <CodeDiff key={file.path} task={task.id} file={file} />)}
      <Problem text={error} />
      <div className="row">
        <button
          onClick={() =>
            void run(async () => {
              await navigator.clipboard.writeText(summary(task));
              setCopied(true);
            })
          }
        >
          {copied ? "Copied" : "Copy summary for a commit"}
        </button>
        <button onClick={onClose}>Close</button>
      </div>
    </Dialog>
  );
}
