# Agent sessions by folder

Use the small **Agent sessions** history button beside **Agent** and **Terminal**.
The picker opens with saved conversations from the folder shown in **Files**,
its parent, and its grandparent. An open-folder icon marks the current Files folder in the tree.
Sessions from other folders show a folder tag. Open **History** to see a
session’s full path.

The **Folders** tree shows where sessions are saved within the **Look in** range.
Select a folder to see its sessions and those in all its subfolders, including
collapsed branches. **Subfolder depth** can narrow the list to the folder itself
or to one, two, or three levels below it. For example, two levels includes
sessions in both `project/run` and `project/run/results` when you select `project`.
The count beside each folder follows that depth and your search and agent filters.
Use the arrow keys to navigate the tree and Enter to select a folder.

Choose **Nearby sessions** to return to the combined list. **Include subfolders**
adds sessions below the outermost folder in this view.
Use **Look in** to narrow the range to one parent or just the
current folder. You can filter the list by agent or search by title, folder
name, or session ID.

Click a conversation to load it in its saved working directory, or
focus its existing terminal if it is already open. Use the row's **History**
button for a text preview. **All sessions** returns to the list; the history
button stays available after resuming. The preview also offers **Resume in
terminal**, and remains available when the agent CLI is not installed.

Use the **pencil** button to rename a conversation and the **trash** button to
delete it. Both actions are also available in the preview. Names are saved in
the agent's own history, remain after restarting GusNotebook, and update any
open GusNotebook terminal tab for that conversation.

Deletion asks for confirmation and permanently removes the selected conversation
and its subagent history from the agent's local storage. It keeps notebooks and
project files. Close any GusNotebook terminal using that conversation before
deleting it; also stop it in an external agent application if it is open there.
Codex management requires a CLI version supporting `thread/name/set` and
`thread/delete`; update the CLI if it reports an unsupported action. Claude titles
use its native `custom-title` metadata records. These actions make no model requests.

Claude and Codex are supported, including conversations started in their own
CLIs outside GusNotebook. These are the histories of the user running
GusNotebook, on that computer. In a remote workspace, the list comes from the
remote computer. Other providers need a native-history adapter; they are not
automatically discovered yet.

GusNotebook reads Codex's `CODEX_HOME` (default `~/.codex`) and Claude's
`CLAUDE_CONFIG_DIR` (default `~/.claude`). Listing and previewing are read-only
and do not require a model request. The CLI must be installed to resume.
Archived Codex conversations and agent subprocess histories are omitted.
Previews show user and assistant text from a bounded recent excerpt, omitting
tool output and images; the agent itself restores the saved conversation.
Lists are paginated, and any discovery limit is shown in the dialog.

New and resumed agent terminals run without command approval prompts: Claude
uses `--dangerously-skip-permissions`, and Codex bypasses command approvals,
sandboxing, and trust prompts for all enabled hooks. Agents have the host user's
filesystem and command access; project `data/access.yaml` rules still apply as
a data-use policy. These options affect GusNotebook launches, without changing
the agents' global configuration. After updating GusNotebook, restart the app
and open or resume an agent to apply changed launch options. Account sign-in
and operating-system permissions remain separate.

GusNotebook records the native session ID and current project association when
its prompt hook runs. On resume, the saved working directory determines project
context, including for externally created conversations. Registered project
folders and subfolders receive project instructions; choosing a project file
in the browser does not change terminal context. Resumed conversations retain their prior
messages and instructions. Use a fresh agent for a clean conversation.

This unifies discovery and access. It does not combine separate conversations
or transfer one agent's internal state to another provider. GusNotebook's
**Sessions** sidebar continues to manage workspace tabs and terminals.
