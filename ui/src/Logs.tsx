import { useCallback, useEffect, useRef, useState } from "react";
import { get } from "./api";
import { Problem } from "./Dialog";
import { LEVELS } from "./words";
import type { LogLevel, LogLine, Logs as LogsData } from "./types";

const text = (line: LogLine) =>
  `${line.time} ${line.level} ${line.logger} ${line.message}`;

function Entry({ line }: { line: LogLine }) {
  const [first = "", ...rest] = line.message.split("\n");
  const tone = line.level === "ERROR" || line.level === "CRITICAL" ? "bad" : line.level === "WARNING" ? "busy" : "";
  return (
    <div className={`entry ${tone}`}>
      <span className="dim">{line.time.slice(11, 19)}</span> <b>{line.level}</b>{" "}
      <span className="dim faint">{line.logger}</span> <span>{first}</span>
      {rest.length > 0 && (
        <details>
          <summary>
            {rest.length} more {rest.length === 1 ? "line" : "lines"}
          </summary>
          <pre>{rest.join("\n")}</pre>
        </details>
      )}
    </div>
  );
}

/** The log, newest at the bottom, looked at again every two seconds while the page is shown. */
export function Logs({ start }: { start: LogLevel }) {
  const [level, setLevel] = useState<LogLevel>(start);
  const [auto, setAuto] = useState(true);
  const [lines, setLines] = useState<LogLine[]>([]);
  const [file, setFile] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const stuck = useRef(true);

  const load = useCallback(async () => {
    try {
      const said = await get<LogsData>(`logs?lines=500&level=${level}`);
      setLines(said.lines);
      setFile(said.file);
      setError("");
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
    }
  }, [level]);

  useEffect(() => {
    void load();
    if (!auto) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [load, auto]);

  // Stays at the newest line, unless the person scrolled up to read.
  useEffect(() => {
    const at = box.current;
    if (at && stuck.current) at.scrollTop = at.scrollHeight;
  }, [lines]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(lines.map(text).join("\n"));
      setCopied("Copied.");
    } catch {
      setCopied("Could not copy. Select the text and copy it.");
    }
  };

  return (
    <div className="logs">
      <div className="row">
        <label className="inline">
          Show only this level and up
          <select
            aria-label="Show only this level and up"
            value={level}
            onChange={(event) => setLevel(event.target.value as LogLevel)}
          >
            {LEVELS.map(([name, words]) => (
              <option key={name} value={name}>
                {words}
              </option>
            ))}
          </select>
        </label>
        <span className="space" />
        <button className="quiet" onClick={() => void load()}>
          Refresh
        </button>
        <button
          className="quiet"
          disabled={!lines.length}
          onClick={() => {
            setCopied("");
            void copy();
          }}
        >
          Copy all
        </button>
      </div>
      <div className="row">
        <span className="dim">Filters this list. Does not change what is saved.</span>
        <span className="space" />
        <label className="pick">
          <input type="checkbox" checked={auto} onChange={(event) => setAuto(event.target.checked)} />
          Refresh every 2 seconds
        </label>
      </div>
      <span className="dim" aria-live="polite" hidden={!copied}>
        {copied}
      </span>
      <Problem text={error} />
      <div
        ref={box}
        className="log"
        role="log"
        aria-label="Log"
        aria-live="off"
        tabIndex={0}
        onScroll={(event) => {
          const at = event.currentTarget;
          stuck.current = at.scrollHeight - at.scrollTop - at.clientHeight < 24;
        }}
      >
        {lines.length ? (
          lines.map((line, index) => <Entry key={index} line={line} />)
        ) : (
          <p className="dim">Nothing logged at this level yet.</p>
        )}
      </div>
      {file && <p className="dim">{file}</p>}
    </div>
  );
}
