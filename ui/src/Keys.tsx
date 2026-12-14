import { Dialog } from "./Dialog";
import { isMac } from "./nav";

const KEYS: [string, string][] = [
  ["N", "Next: your turn"],
  ["Shift+A", "Accept"],
  ["E", "Edit"],
  ["R", "Ask for a change, or reopen"],
  ["/", "Ask about this step"],
  ["M", "Change the plan at a box"],
  [isMac ? "Cmd+," : "Ctrl+,", "Settings"],
  ["?", "This list"],
];
const EDITOR: [string, string][] = [
  ["Ctrl+Space", "Offer names"],
  ["Hover", "Types and help"],
  ["Ctrl+Shift+Space", "Parameters"],
  ["F12", "Go to definition"],
  ["Shift+F12", "Find uses"],
  ["F2", "Rename"],
  ["Shift+Alt+F", "Format"],
  ["Ctrl+F", "Find and replace"],
  ["Ctrl+/", "Comment"],
  ["Ctrl+D", "Select the next same word"],
  ["Alt+Click", "One more cursor"],
  ["Alt+↑ ↓", "Move the line"],
  ["F8", "Next error"],
  ["Ctrl+Shift+[ ]", "Fold, unfold"],
  ["Ctrl+Z", "Undo"],
  ["Esc, then Tab", "Leave the editor"],
];

export function Keys({ onClose }: { onClose: () => void }) {
  return (
    <Dialog title="Keyboard" onClose={onClose}>
      {[KEYS, EDITOR].map((list, index) => (
        <table key={index} className="keys">
          <caption>{index ? "In the editor" : "Anywhere else"}</caption>
          <tbody>
            {list.map(([key, does]) => (
              <tr key={key}>
                <th>
                  <kbd>{key}</kbd>
                </th>
                <td>{does}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ))}
      <div className="row">
        <button onClick={onClose}>Close</button>
      </div>
    </Dialog>
  );
}
