import pytest

from app.bot.handlers.edit import parse_edit_command_text, parse_rename_command_text


def test_parse_edit_command_opens_recipe_card() -> None:
    assert parse_edit_command_text("/edit завтрак 3") == ("завтрак", 3)


def test_parse_rename_command_updates_title_directly() -> None:
    assert parse_rename_command_text("/rename завтрак 3 Сырники") == (
        "завтрак",
        3,
        "Сырники",
    )


def test_parse_plain_rename_command_updates_title_directly() -> None:
    assert parse_rename_command_text("rename ужин 12 Рыба с овощами") == (
        "ужин",
        12,
        "Рыба с овощами",
    )


def test_parse_edit_command_rejects_extra_title_payload() -> None:
    with pytest.raises(ValueError):
        parse_edit_command_text("/edit обед 2 название Суп")
