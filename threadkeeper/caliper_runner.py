"""Caliper runs the ablation and attempts. The installed CLI gets text only."""
from __future__ import annotations

import json
from pathlib import Path
import time

from caliper import runner
from caliper.harness.base import AttemptResult, ConversationTurn, HarnessBackend
from caliper.judge.base import JudgeResult
from caliper.schema.spec import EvalSpec
from caliper.skills import install_skills

from .caliper_client import Client, ClientUnavailable
from .config import CURATOR_CALIPER_ARM_TIMEOUT_S
from .ingest import _scrub_dialog_secrets


def skill_text(folder: Path) -> str:
    """Check all staged files before spending quota or sending even the description."""
    try:
        files = {
            str(path.relative_to(folder)): path.read_text(encoding="utf-8")
            for path in sorted(folder.rglob("*")) if path.is_file()
        }
    except UnicodeDecodeError:
        raise ClientUnavailable("skill_requires_utf8_text") from None
    if not files.get("SKILL.md"):
        raise ClientUnavailable("missing_skill_text")
    if any(_scrub_dialog_secrets(value) != value for value in files.values()):
        raise ClientUnavailable("possible_secret_in_skill: check the skill and its support files")
    text = json.dumps(files, ensure_ascii=False)
    if len(text) > 100_000:
        raise ClientUnavailable("skill_text_over_100000_characters")
    return text


def _load_skill(ctx) -> ConversationTurn:
    ref, = ctx.skill_refs
    root = Path(ctx.isolated_home) / "skills"
    install_skills(ctx.skill_refs, root, ctx.forbidden_files)
    text = skill_text(root / ref.name)
    # This is the harness's forced read, never a claim of spontaneous discovery.
    return ConversationTurn(
        role="tool", content=text, tool_name="LoadSkill",
        tool_input={"path": f"{ref.name}/SKILL.md"}, tool_output=text,
    )


class TextHarness(HarnessBackend):
    def __init__(self, client: Client):
        self.client = client
        self._model = client.model or None
        self.deadline = time.monotonic() + CURATOR_CALIPER_ARM_TIMEOUT_S

    @property
    def name(self):
        return self.client.backend

    def cli_version(self, *, prompt=False):
        return self.client.version()

    def run(self, ctx):
        started = time.monotonic()
        transcript = [ConversationTurn(role="user", content=ctx.prompt)]
        prompt = ctx.prompt
        if ctx.skill_refs:
            loaded = _load_skill(ctx)
            transcript.append(loaded)
            prompt += "\n\nApply the following skill files to this task:\n" + loaded.content
        remaining = min(ctx.timeout, self.deadline - time.monotonic())
        if remaining <= 0:
            raise TimeoutError("Caliper arm timed out")
        output, model = self.client.answer(ctx.workdir, remaining, prompt)
        if not output.strip() or not model or (self.model and self.model != model):
            raise ValueError("invalid answer or unexpected model")
        transcript.append(ConversationTurn(role="assistant", content=output))
        return AttemptResult(
            transcript, output, 0, time.monotonic() - started, resolved_model=model,
        )


class OutputJudge:
    """Only Curator scenarios have answer keys. Historical answers are graded blind later."""
    backend = "local"
    model = None
    prompt_version = None

    def __init__(self, tasks):
        self.expected = {task["name"]: task.get("expected") for task in tasks}

    def cli_version(self):
        return None

    def evaluate(self, *, task, transcript, **kwargs):
        answer = transcript[-1].content
        expected = self.expected[task.name]
        passed = bool(answer.strip()) if expected is None else answer.removesuffix("\n") == expected
        return JudgeResult(passed=passed)


def _reject_warning(message):
    raise ValueError("inconsistent Caliper environment")


def run_arm(client, skill, tasks, *, control, repetitions, attempt_timeout):
    # Never accept setup, assert, cleanup, remote sources or MCP from a stored suite.
    checks = [
        {"name": task["name"], "prompt": task["prompt"], "expect": "Check returned text"}
        for task in tasks
    ]
    spec = EvalSpec(
        skills=[f"./{skill.name}/SKILL.md"], tasks=checks, user_customizations=False,
    )
    result = runner.run(
        spec, skill.parent / "comparison.eval.yaml", TextHarness(client), OutputJudge(tasks),
        ablate=[skill.name] if control else [], k=repetitions, workers=3,
        timeout=attempt_timeout, on_warning=_reject_warning,
    )
    return result.model_dump(mode="json")
