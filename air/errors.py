class PortUnavailable(RuntimeError):
    """另一本机端点暂时不可达，调用方应返回 503 并保留原状。"""


class CustodyUnavailable(PortUnavailable):
    """本场实送音频暂不可安全落存或取回。"""
