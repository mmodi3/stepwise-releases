import { useEffect, useState } from "react";
import type { Task } from "./types";

// The secret comes after the # of the first address, which no server ever sees. It is kept for
// this tab only, so that a reload still works.
const first = location.hash.slice(1);
if (first && !first.startsWith("/")) {
  sessionStorage.setItem("token", first);
  history.replaceState(null, "", "/");
}
export const token = sessionStorage.getItem("token") ?? "";

/** More about an error than its message, such as a traceback while debugging. */
const details = new Map<string, string>();
export const detailOf = (message: string) => details.get(message) ?? "";

async function ask<T>(path: string, body?: object): Promise<T> {
  let answer: Response;
  try {
    answer = await fetch(`/api/${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: body === undefined ? null : JSON.stringify(body),
    });
  } catch {
    throw new Error("Stepwise is not answering. Open it again.");
  }
  const said: unknown = await answer.json().catch(() => null);
  if (answer.ok) return said as T;
  const known = said !== null && typeof said === "object" && "error" in said;
  const message = known ? String(said.error) : `Something went wrong (${answer.status}).`;
  const more = known && "detail" in said && said.detail ? String(said.detail) : "";
  if (more) details.set(message, more);
  throw new Error(message);
}

export const get = <T,>(path: string) => ask<T>(path);
export const post = <T = unknown,>(path: string, body: object = {}) => ask<T>(path, body);

export type Live = { task: Task | null; output: string; lost: boolean; gone: string };

/** Follows one task, or only keeps the app open when there is none. */
export function useLive(task: string | null): Live {
  const [live, setLive] = useState<Live>({ task: null, output: "", lost: false, gone: "" });
  useEffect(() => {
    let over = false;
    let socket: WebSocket | undefined;
    let again: number | undefined;
    const open = () => {
      socket = new WebSocket(`ws://${location.host}/api/live`);
      socket.onopen = () => {
        socket?.send(JSON.stringify({ token, task }));
        setLive((was) => ({ ...was, lost: false }));
      };
      socket.onmessage = (event) => {
        const said = JSON.parse(String(event.data)) as Partial<Live>;
        if (said.gone) over = true;
        setLive((was) => ({ ...was, ...said, lost: false }));
      };
      socket.onclose = () => {
        if (over) return;
        setLive((was) => ({ ...was, lost: true }));
        again = window.setTimeout(open, 1500);
      };
    };
    open();
    return () => {
      over = true;
      window.clearTimeout(again);
      socket?.close();
    };
  }, [task]);
  return live;
}

/** Runs something the person asked for, and keeps why it failed. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (act: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    setError("");
    try {
      await act();
      return true;
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run, clear: () => setError("") };
}
