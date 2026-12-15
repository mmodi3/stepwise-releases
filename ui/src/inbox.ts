import { useEffect, useState } from "react";
import { get } from "./api";
import type { Inbox } from "./types";

/** Requests that already brought the person to Home, so that each does it once. The page is
 * told the oldest request, which Home shows, and the newest, which says whether one came. */
const fetched = new Set<string>();

/**
 * The oldest task request from the command line, looked for wherever the person is. A new one
 * brings them to Home, where it fills in the form (or waits as a banner while they type there).
 */
export function useInbox(): Inbox | null {
  const [request, setRequest] = useState<Inbox | null>(null);
  useEffect(() => {
    let busy = false;
    const look = async () => {
      if (busy) return;
      busy = true;
      try {
        const found = await get<Inbox | null>("inbox");
        setRequest((was) => (was?.id === found?.id ? was : found));
        if (found && !fetched.has(found.newest)) {
          // Never leave a half-written message in a task's chat: wait until the box is empty.
          const typing = [...document.querySelectorAll<HTMLTextAreaElement>(".chat textarea")].some(
            (box) => box.value.trim() !== "",
          );
          if (!typing) {
            fetched.add(found.newest);
            if (!/^#?\/?$/.test(location.hash)) location.hash = "/";
          }
        }
      } catch {
        // Not answering now: the next look tries again.
      } finally {
        busy = false;
      }
    };
    void look();
    const timer = window.setInterval(() => void look(), 2000);
    addEventListener("focus", look);
    return () => {
      window.clearInterval(timer);
      removeEventListener("focus", look);
    };
  }, []);
  return request;
}
