"""Domain errors for Altinn 3 systembruker management."""

from myntos.domain.ledger.errors import LedgerError


class AltinnSystemUserError(LedgerError):
    """Base error for Altinn 3 systembruker lifecycle and validation failures."""


class SystemUserNotAvailableError(AltinnSystemUserError):
    """Maskinporten or Altinn vendor settings are not configured on this deployment."""


class SystemUserRequestNotFoundError(AltinnSystemUserError):
    """No Altinn system-user request exists for this company."""


class SystemUserNotApprovedError(AltinnSystemUserError):
    """The company has not yet approved a system user in Altinn for this resource."""


class SystemUserRemoteError(AltinnSystemUserError):
    """Altinn or Maskinporten refused or could not complete the system-user call."""


class InvalidSystemUserResourceError(AltinnSystemUserError):
    """A requested Altinn resource is outside what Myntos declares in the system register."""


class SystemUserRateLimitedError(AltinnSystemUserError):
    """Too many Altinn 3 system-user requests were created in the last rolling hour."""


class SystemUserOrgnrMismatchError(AltinnSystemUserError):
    """Altinn's system-user request names a different organisation number than this company."""


class DialogNotFoundError(LedgerError):
    """The requested Altinn dialog does not exist for this company."""


class InvalidDialogQueryError(LedgerError):
    """A query parameter for listing Altinn dialogs is invalid."""


class DialogportenRemoteError(LedgerError):
    """Altinn Dialogporten could not be reached or failed unexpectedly."""


class ClientDelegationsScopeMissingError(LedgerError):
    """The deployment's ID-porten client lacks altinn:clientdelegations/myclients.read."""
