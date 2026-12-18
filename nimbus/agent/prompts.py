
from nimbus.config import ROOT


def read_prompt(name: str) -> str:
    path = ROOT / "prompts" / name
    return path.read_text(encoding="utf-8").strip()


SYSTEM = read_prompt("system.md")
AGENT_RULES = read_prompt("agent.md")
ANSWER_INSTRUCTIONS = read_prompt("answer.md")
JUDGE_PROMPT = read_prompt("judge.md")
