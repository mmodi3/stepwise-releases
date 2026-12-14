import { useEffect, useState } from "react";
import { get, post } from "./api";
import type { Settings, ThemeSetting } from "./types";
import { Icon } from "./Icon";

const query = matchMedia("(prefers-color-scheme: light)");
const system = () => (query.matches ? "light" : "dark");
const saved = document.documentElement.dataset.theme;
document.documentElement.dataset.theme = saved === "light" || saved === "dark" ? saved : system();

let chosen: ThemeSetting = "system";
const changed = new Set<() => void>();

/** Shows a theme now, for the setting it came from. System follows the computer. */
export function applyTheme(setting: ThemeSetting) {
  chosen = setting;
  document.documentElement.dataset.theme = setting === "system" ? system() : setting;
  changed.forEach((tell) => tell());
}

query.addEventListener("change", () => {
  if (chosen === "system") applyTheme("system");
});

// The window follows the saved theme. When it cannot be read, the page keeps what it was given.
void get<Settings>("settings").then(
  (said) => {
    const theme = said.values.theme;
    if (theme === "system" || theme === "light" || theme === "dark") applyTheme(theme);
  },
  () => undefined,
);

export function ThemeButton() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  useEffect(() => {
    const tell = () => setTheme(document.documentElement.dataset.theme);
    changed.add(tell);
    return () => void changed.delete(tell);
  }, []);
  const other = theme === "dark" ? "light" : "dark";
  return (
    <button
      className="quiet"
      aria-label={`Use the ${other} look`}
      title={`Use the ${other} look`}
      onClick={() => {
        applyTheme(other);
        void post("settings", { values: { theme: other } }).catch(() => undefined);
      }}
    >
      <Icon name={theme === "dark" ? "sun" : "moon"} />
    </button>
  );
}
