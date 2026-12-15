import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { Home } from "./Home";
import { useInbox } from "./inbox";
import { SETTINGS, leaveSettings, openSettings } from "./nav";
import { SettingsView } from "./Settings";
import { TaskView } from "./TaskView";
import "@xyflow/react/dist/base.css";
import "./style.css";

function taskInAddress(): string | null {
  return /^#\/task\/([a-f0-9]+)$/.exec(location.hash)?.[1] ?? null;
}

function App() {
  const [task, setTask] = useState(taskInAddress);
  const [settings, setSettings] = useState(location.hash === SETTINGS);
  // Looked for on every screen: a task from the command line brings the person to Home.
  const request = useInbox();
  useEffect(() => {
    const follow = () => {
      setTask(taskInAddress());
      setSettings(location.hash === SETTINGS);
    };
    // Ctrl+, or Cmd+, opens Settings from anywhere, and again closes it.
    const keys = (event: KeyboardEvent) => {
      if (event.key !== "," || !(event.ctrlKey || event.metaKey) || event.altKey) return;
      event.preventDefault();
      if (location.hash === SETTINGS) leaveSettings();
      else openSettings();
    };
    addEventListener("hashchange", follow);
    addEventListener("keydown", keys);
    return () => {
      removeEventListener("hashchange", follow);
      removeEventListener("keydown", keys);
    };
  }, []);
  if (settings) return <SettingsView />;
  return task ? <TaskView key={task} id={task} /> : <Home request={request} />;
}

// The window, not a web page: no context menu outside text, controls never drag the window,
// and a window in the background looks it.
const html = document.documentElement;
if (new URLSearchParams(location.search).get("chrome") === "mac") html.dataset.chrome = "mac";
addEventListener("blur", () => (html.dataset.inactive = ""));
addEventListener("focus", () => delete html.dataset.inactive);
addEventListener("contextmenu", (event) => {
  const at = event.target as HTMLElement;
  if (event.altKey || at.closest("input, textarea, .cm-editor, pre, code, .lines .text, .log")) return;
  event.preventDefault();
});

const root = document.getElementById("root");
// Pressing a control in the toolbar is not the start of moving the window.
root?.addEventListener("mousedown", (event) => {
  const at = event.target as HTMLElement;
  if (at.closest(".pywebview-drag-region") && at.closest("button, a, input, select, textarea, label, [role=group]"))
    event.stopPropagation();
});
if (root)
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
