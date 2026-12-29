"""Console IO abstraction so every rule is testable with scripted answers."""
from __future__ import annotations

from .text import CONFIRM_WORDS, norm


class IO:
    def __init__(self, input_fn=input, output_fn=print):
        self._in = input_fn
        self._out = output_fn

    def say(self, text: str = "") -> None:
        self._out(text)

    def ask(self, prompt: str) -> str:
        """Raises EOFError / KeyboardInterrupt if the user/stdin goes away."""
        return self._in(prompt).strip()

    def confirm(self, prompt: str, accept=CONFIRM_WORDS) -> bool:
        """Default-deny: only an exact accepted token returns True. EOF/Ctrl+C/anything else = NO."""
        try:
            answer = self.ask(prompt)
        except (EOFError, KeyboardInterrupt):
            self.say("(no answer - treated as NO)")
            return False
        return norm(answer) in accept


class ScriptedIO(IO):
    """Feeds pre-recorded answers, records output. Used by tests and --answers."""

    def __init__(self, answers=(), echo: bool = False):
        self.answers = list(answers)
        self.out: list[str] = []
        self.echo = echo
        super().__init__(self._next, self.out.append)

    def _next(self, prompt: str) -> str:
        self.out.append(prompt)
        if not self.answers:
            raise EOFError
        ans = self.answers.pop(0)
        if self.echo:
            print(f"{prompt}{ans}")
        return ans

    @property
    def transcript(self) -> str:
        return "\n".join(self.out)
