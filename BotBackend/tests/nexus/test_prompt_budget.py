"""Task prompts keep the goal first and last and stay inside their size limit."""
from app.nexus.application import prompt_budget
from app.nexus.application.prompt_budget import Part
from app.services.operator_rules_service import OperatorRulesService


def test_goal_first_and_last_and_parts_capped():
    text = prompt_budget.build("open calculator", [Part("LATEST OUTPUT", "x" * 9000, 4000, 80)])
    assert text.startswith("### GOAL\nopen calculator")
    assert text.rstrip().endswith("### REMEMBER THE GOAL\nopen calculator")
    assert len(text) < 4300
    assert "[cut to keep the prompt short]" in text


def test_least_important_part_goes_first_when_too_big():
    parts = [Part("IMPORTANT", "a" * 3000, 4000, 90), Part("WEB HELP", "b" * 3000, 4000, 10)]
    text = prompt_budget.build("goal", parts, total_chars=4000)
    assert "a" * 2000 in text
    assert "### WEB HELP" not in text


def test_empty_parts_are_left_out():
    text = prompt_budget.build("goal", [Part("APP NOTES", "  ", 1000, 50)])
    assert "APP NOTES" not in text


def test_rules_owner_first_and_size_limited(tmp_path):
    svc = OperatorRulesService(tmp_path / "rules.json")
    for i in range(30):
        svc.add_or_update_rule(f"learned rule number {i} about topic{i} " + "words " * 60, learned_from="auto:chat")
    svc.add_or_update_rule("Always reply in Hinglish", learned_from="manual")
    block = svc.format_rules_for_prompt("calculator kholo", max_chars=1500)
    assert len(block) <= 1500
    assert block.splitlines()[1] == "- Always reply in Hinglish"
    assert all(len(line) <= 222 for line in block.splitlines())
