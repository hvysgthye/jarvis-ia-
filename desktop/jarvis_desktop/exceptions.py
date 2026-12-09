"""Excepciones tipadas fail-closed para el cliente desacoplado JARVIS Desktop (ADR-030)."""


class DesktopClientError(RuntimeError):
    """Error base del cliente desacoplado JARVIS Desktop."""

    def __init__(self, message: str, *, reason_code: str = "DESKTOP_CLIENT_ERROR") -> None:
        super().__init__(message)
        self.reason_code = reason_code


class GatewayUnavailableError(DesktopClientError):
    """Error explícito cuando el Gateway de JARVIS Modular no responde (`GATEWAY_UNAVAILABLE`)."""

    def __init__(self, message: str = "JARVIS Modular Gateway is unavailable.") -> None:
        super().__init__(message, reason_code="GATEWAY_UNAVAILABLE")


class DesktopAuthError(PermissionError):
    """Error fail-closed ante ausencia, revocación o rechazo de credenciales Bearer (`ADR-012`)."""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


class SingleInstanceConflictError(DesktopClientError):
    """Error cuando ya existe una instancia activa de JARVIS Desktop."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code="SINGLE_INSTANCE_CONFLICT")


class KeystoreSecurityError(DesktopClientError):
    """Error fail-closed al cifrar, descifrar o persistir credenciales en el keystore del SO."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code="KEYSTORE_SECURITY_ERROR")
