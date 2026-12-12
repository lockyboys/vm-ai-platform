"""Entry point for private backup and rotation dry-run; no registry mutation."""
from oauth_client_secret_rotation import prepare

if __name__ == "__main__":
    prepare()
