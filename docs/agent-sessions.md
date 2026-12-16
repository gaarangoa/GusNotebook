# Agent sessions by folder

Click the history icon beside the terminal button at the top of the chat panel.
Each time you open the picker, it selects the current **Files** folder and
shows its sessions and those in all its subfolders, including collapsed branches.
Choose **All sessions** to browse the computer running GusNotebook.

The **Folders** tree shows the paths recorded in agent history and their parents,
including mounted drives. An open-folder icon marks the current **Files** folder
even if it has no saved sessions. Selecting another folder here leaves **Files** unchanged.
Use the arrow keys to navigate the tree and Enter to select a folder.

Filter by agent or search by title, folder name, or session ID. Counts in the
tree include all matching sessions in each folder and its subfolders. Hover
over a session title or open **History** to see its full folder path.

Click a conversation to load it in its saved working directory. If it's already
open here, GusNotebook focuses its terminal. If it's open in another workspace,
choose **Close and resume here** to stop that terminal and reopen the saved
conversation with this workspace's instructions. This interrupts work running
in that terminal. **Cancel** leaves it running. Other terminals stay open.

To continue with a different agent, click the robot, choose an agent under
**Continue this chat with**, and send your next message. The new agent opens
in the original folder and receives the first available request and recent
exchanges. Long messages may be
shortened, especially for Pi. The excerpts become part of that agent's saved
conversation. Running commands and private tool output stay with the original
agent. Use **New chat** for a fresh conversation in the **Files** folder.

Use the row's **History** button for a text preview. **All sessions** returns to the list. The history
button stays available after resuming. The preview also offers **Resume in
terminal**, and remains available when the agent CLI is not installed.

Use the **pencil** button to rename a conversation and the **trash** button to
delete it. Both actions are also available in the preview. Names are saved in
the agent's own history, remain after restarting GusNotebook, and update any
open GusNotebook window for that conversation.

Deletion asks for confirmation and permanently removes the selected conversation
and its subagent history from the agent's local storage. It keeps notebooks and
project files. Close any GusNotebook terminal using that conversation before
deleting it; also stop it in an external agent application if it is open there.
Codex management requires a CLI version supporting `thread/name/set` and
`thread/delete`; update the CLI if it reports an unsupported action. Claude titles
use its native `custom-title` metadata records. These actions make no model requests.

Claude and Codex include conversations started in their own CLIs outside
GusNotebook. Pi uses a private agent directory under the GusNotebook state
directory (`pi/sessions` for conversations). Your usual `~/.pi/agent` stays
separate. Pi renames append a native `session_info` entry. Resuming a Pi
conversation uses the model server currently selected in **Settings → Pi**,
which can receive earlier messages. In a remote workspace, the list comes
from the computer running GusNotebook.

GusNotebook reads Codex's `CODEX_HOME` (default `~/.codex`) and Claude's
`CLAUDE_CONFIG_DIR` (default `~/.claude`). Listing and previewing are read-only
and do not require a model request. The CLI must be installed to resume.
Archived Codex conversations and agent subprocess histories are omitted.
Previews show user and assistant text from a bounded recent excerpt, omitting
tool output and images; the agent itself restores the saved conversation.
Lists are paginated, and any discovery limit is shown in the dialog.

New and resumed agent terminals run without command approval prompts: Claude
uses `--dangerously-skip-permissions`, and Codex bypasses command approvals,
sandboxing, and trust prompts for all enabled hooks. Pi runs its built-in
file and shell tools directly. Agents have the host user's
filesystem and command access; project `data/access.yaml` rules still apply as
a data-use policy. These options affect GusNotebook launches, without changing
the agents' global configuration. After updating GusNotebook, restart the app
and open or resume an agent to apply changed launch options. Account sign-in
and operating-system permissions remain separate.

GusNotebook records the native session ID and current project association when
its prompt hook runs. On resume, the saved working directory determines project
context, including for externally created conversations. Registered project
folders and subfolders receive a project reminder. Choosing a project file
in the browser does not change terminal context. Resumed conversations retain their prior
messages and instructions. Use a fresh agent for a clean conversation.

This unifies discovery and access. It does not combine separate conversations
or transfer one agent's internal state to another provider. GusNotebook's
**Sessions** sidebar continues to manage workspace tabs and terminals.
