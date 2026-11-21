"""Runtime file locations: CODE_DIR is this folder, HOME is AMPERO_HOME, else CLAUDE_PLUGIN_DATA, else CODE_DIR."""
import os

CODE_DIR = os.path.dirname(os.path.abspath(__file__))


def _env_dir(name: str) -> str:
    """The variable's value, or "" when it is unset, blank or an unsubstituted placeholder such as ${user_config.x}."""
    v = os.environ.get(name, "").strip()
    return "" if v.startswith("${") else v


# A plugin install must not fall back to CODE_DIR: updates replace the plugin folder and would take the backups along.
_env = _env_dir("AMPERO_HOME") or _env_dir("CLAUDE_PLUGIN_DATA")
HOME = os.path.abspath(os.path.expanduser(_env)) if _env else CODE_DIR
