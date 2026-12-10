from app.extensions.clients.extension import ClientsExtension


def make(deps):
    return ClientsExtension()


__all__ = ["ClientsExtension", "make"]
