from app.extensions.self_hosted.extension import SelfHostedExtension


def make(deps):
    return SelfHostedExtension(
        deps.get("prober"), deps.get("fingerprinter"), deps.get("signatures", [])
    )


__all__ = ["SelfHostedExtension", "make"]
