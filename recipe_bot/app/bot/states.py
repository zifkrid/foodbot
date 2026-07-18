from aiogram.fsm.state import State, StatesGroup


class UploadStates(StatesGroup):
    waiting_for_file = State()
    reviewing_draft = State()
    editing_title = State()
    editing_ingredients = State()
    editing_steps = State()


class EditStates(StatesGroup):
    editing_title = State()
    editing_ingredients = State()
    editing_steps = State()


class PlanningStates(StatesGroup):
    waiting_for_text_plan = State()
