import keyring

SERVICE_NAME = "PrintiumApp"


def save_tokens(access_token, refresh_token):
    keyring.set_password(SERVICE_NAME, "access_token", access_token)
    keyring.set_password(SERVICE_NAME, "refresh_token", refresh_token)


def load_tokens():
    access = keyring.get_password(SERVICE_NAME, "access_token")
    refresh = keyring.get_password(SERVICE_NAME, "refresh_token")
    if access and refresh:
        return access, refresh
    return None, None


def clear_tokens():
    keyring.delete_password(SERVICE_NAME, "access_token")
    keyring.delete_password(SERVICE_NAME, "refresh_token")
