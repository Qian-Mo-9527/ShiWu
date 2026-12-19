"""从数据库记录提取二维特征并进行 K-Means 聚类。统计结果只在内存中保存。"""
from dataclasses import dataclass
import math

PRODUCT = "商品分析"
USER = "用户分析"
MAX_K = 5


@dataclass(frozen=True)
class Sample:
    name: str
    x: float
    y: int
    row: dict


@dataclass
class Result:
    samples: list[Sample]
    labels: list[int]
    centers: list[tuple[float, float]]
    log_axes: tuple[bool, bool]


def samples_for(store, mode):
    if mode == PRODUCT:
        return [Sample(row["name"], row["price"] / 100,
                       sum(not c.isspace() for c in row["description"]), row)
                for row in store.products()]
    return [Sample(row["nickname"], row["balance"] / 100,
                   row["listings"], row) for row in store.user_stats()]


def limit_k(samples):
    return min(MAX_K, len({(s.x, s.y) for s in samples}))


def transform(value, log):
    # 加 1 后再取对数，余额和发布数量为 0 的新账号也会参与计算。
    return math.log1p(value) if log else value


def analyze(samples, requested_k):
    """离散特征少于 K 时自动缩减。各组按横轴中心从低到高编号。"""
    if not samples:
        return Result([], [], [], (False, False))
    k = min(max(int(requested_k), 1), limit_k(samples))
    xs = [s.x for s in samples]
    ys = [s.y for s in samples]
    # 分布跨距大时拉开低值附近的点，图表与算法使用相同的变换。
    logs = tuple((1 + max(v)) / (1 + min(v)) >= 10 for v in (xs, ys))
    pairs = [(transform(x, logs[0]), transform(y, logs[1])) for x, y in zip(xs, ys)]
    if k == 1:
        center = tuple(sum(values) / len(samples) for values in zip(*pairs))
        return Result(samples, [0] * len(samples), [center], logs)
    from sklearn.cluster import KMeans
    from sklearn.preprocessing import StandardScaler
    from threadpoolctl import threadpool_limits

    scaler = StandardScaler()
    features = scaler.fit_transform(pairs)
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=k, n_init=20, random_state=42)
        model.fit(features)
    centers = scaler.inverse_transform(model.cluster_centers_)
    order = sorted(range(k), key=lambda i: tuple(centers[i]))
    index = {old: new for new, old in enumerate(order)}
    return Result(samples, [index[i] for i in model.labels_],
                  [tuple(centers[i]) for i in order], logs)

