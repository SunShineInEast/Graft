"""Common interface for GRAFT provider drivers."""


class BaseDriver:
    @property
    def name(self) -> str:
        """Return the provider's configuration name."""
        raise NotImplementedError

    def send_prompt(self, prompt: str) -> None:
        """Send a prompt to the provider."""
        raise NotImplementedError

    def receive_response(self) -> str:
        """Return the provider's response as text."""
        raise NotImplementedError
