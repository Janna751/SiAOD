#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ДЗ 4. Кейс hh.ru «Семантический подбор резюме и вакансий» — стартовая заготовка.

Заготовка — это каркас, а не решение: заполните все TODO самостоятельно
в соответствии с КИМ-04 и правилами использования генеративного ИИ
(docs/ai-verification.md).

Запуск:  python dz04-semantic-matching-starter.py --variant N
Данные:  python scripts/generate_data.py --variant N --only embeddings
         (из корня репозитория). Для отладки заготовка использует встроенный
         генератор кластерных псевдо-эмбеддингов с тем же seed; итоговые
         замеры и recall@k в отчёте — на данных своего варианта.
"""
from __future__ import annotations

import argparse
import math
import random
import statistics
import time
import json
import matplotlib.pyplot as plt
import csv

Vector = list[float]

# ---------------------------------------------------------------------------
# 0. Параметры и отладочные данные: кластерные псевдо-эмбеддинги «профессий»
# ---------------------------------------------------------------------------

DIM = 24                 # размерность векторов (в данных варианта: 16–32)
N_CLUSTERS = 8           # число кластеров-«профессий»
K = 10                   # k ближайших вакансий для каждого резюме
M_BITS = [4, 8, 12, 16]  # число гиперплоскостей (бит подписи) для сравнения
REPEATS = 5              # повторов на замер (методика — docs/reproducibility.md)


def make_clustered_vectors(rng: random.Random, count: int, dim: int = DIM,
                           n_clusters: int = N_CLUSTERS) -> list[Vector]:
    """Отладочные псевдо-эмбеддинги: центр случайной «профессии» + гауссов шум."""
    centers = [[rng.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(n_clusters)]
    vectors: list[Vector] = []
    for _ in range(count):
        center = centers[rng.randrange(n_clusters)]
        vectors.append([x + rng.gauss(0.0, 0.35) for x in center])
    return vectors


# ---------------------------------------------------------------------------
# 1. Точный поиск: косинусная близость и линейный скан
#    (векторные операции можно ускорить numpy, логика поиска — собственная)
# ---------------------------------------------------------------------------


def cosine_similarity(u: Vector, v: Vector) -> float:
    """Косинусная близость ненулевых векторов u и v. Сложность: TODO (обосновать)."""
    dot = sum(x * y for x, y in zip(u, v))
    norm_u = math.sqrt(sum(x * x for x in u))
    norm_v = math.sqrt(sum(y * y for y in v))
    return dot / (norm_u * norm_v)


def exact_top_k(query: Vector, base: list[Vector], k: int) -> list[int]:
    """Линейный скан: индексы k ближайших к query векторов base.

    Порядок — по убыванию косинусной близости; при равенстве — меньший индекс.
    Если k больше размера базы — вернуть все индексы. Сложность: TODO.
    """
    scored = [(cosine_similarity(query, v), i) for i, v in enumerate(base)]
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [i for _, i in scored[:k]]


# ---------------------------------------------------------------------------
# 2. Ускорение: LSH-подпись случайными гиперплоскостями
#    + собственная хеш-таблица бакетов (по образцу ЛР 8)
# ---------------------------------------------------------------------------


def random_hyperplanes(m: int, dim: int, rng: random.Random) -> list[Vector]:
    """m случайных гиперплоскостей: нормали размерности dim (гауссовы координаты)."""
    return [[rng.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(m)]


def lsh_signature(v: Vector, planes: list[Vector]) -> int:
    """LSH-подпись вектора: целое из m бит.

    Бит i равен 1, если скалярное произведение v с i-й гиперплоскостью
    неотрицательно, иначе 0. Подпись не зависит от масштаба вектора.
    """
    sig = 0
    for i, plane in enumerate(planes):
        dot = sum(x * y for x, y in zip(v, plane))
        if dot >= 0:
            sig |= (1 << i)
    return sig


class BucketHashTable:
    """Хеш-таблица «подпись -> список индексов векторов», метод цепочек.

    Собственная реализация по образцу ЛР 8. Использовать готовые
    ассоциативные контейнеры (dict и т. п.) для хранения бакетов запрещено —
    dict допустим только как эталон в self_check().
    """

    def __init__(self, n_slots: int = 1024) -> None:
        # Каждый слот — цепочка пар (подпись, список индексов).
        self._slots: list[list[tuple[int, list[int]]]] = [[] for _ in range(n_slots)]

    def _slot_index(self, signature: int) -> int:
        """Номер слота для подписи (хеш-функция). Сложность: TODO."""
        return signature % len(self._slots)

    def add(self, signature: int, index: int) -> None:
        """Добавить индекс вектора в бакет его подписи. Сложность: TODO."""
        slot = self._slot_index(signature)
        for sig, indices in self._slots[slot]:
            if sig == signature:
                indices.append(index)
                return
        self._slots[slot].append((signature, [index]))

    def get(self, signature: int) -> list[int]:
        """Список индексов бакета подписи; пустой список, если бакета нет."""
        slot = self._slot_index(signature)
        for sig, indices in self._slots[slot]:
            if sig == signature:
                return indices
        return []


def lsh_top_k(query: Vector, base: list[Vector], k: int,
              planes: list[Vector], table: BucketHashTable) -> list[int]:
    """Приближённый поиск: кандидаты — бакет подписи запроса, далее точный отбор.

    Если кандидатов меньше k — вернуть всех найденных (recall@k это учтёт).
    Сложность запроса: TODO (через ожидаемый размер бакета).
    """
    sig = lsh_signature(query, planes)
    candidates = table.get(sig)
    if not candidates:
        return []
    candidate_vecs = [base[i] for i in candidates]
    local_top_k = exact_top_k(query, candidate_vecs, k)
    return [candidates[i] for i in local_top_k]


def recall_at_k(exact_ids: list[int], approx_ids: list[int]) -> float:
    """Доля точных top-k ответов, найденных приближённым поиском (0.0–1.0)."""
    if not exact_ids:
        return 0.0
    exact_set = set(exact_ids)
    approx_set = set(approx_ids)
    return len(exact_set & approx_set) / len(exact_set)


# ---------------------------------------------------------------------------
# 3. Репрезентативные тесты и сверка с эталоном (шаги 1–3 методики верификации)
# ---------------------------------------------------------------------------


def _reference_cosine(u: Vector, v: Vector) -> float:
    """Эталон из стандартной библиотеки: косинус через math.fsum и math.sqrt."""
    dot = math.fsum(x * y for x, y in zip(u, v))
    norm_u = math.sqrt(math.fsum(x * x for x in u))
    norm_v = math.sqrt(math.fsum(y * y for y in v))
    return dot / (norm_u * norm_v)


def _reference_top_k(query: Vector, base: list[Vector], k: int) -> list[int]:
    """Эталон точного поиска: sorted() по убыванию косинуса, при равенстве — индекс."""
    order = sorted(range(len(base)),
                   key=lambda i: (-_reference_cosine(query, base[i]), i))
    return order[:k]


def self_check() -> None:
    """Граничные и типовые случаи + сверка с эталонами из стандартной библиотеки."""
    # --- косинусная близость: сонаправленные, ортогональные, противоположные ---
    assert math.isclose(cosine_similarity([1.0, 0.0], [2.0, 0.0]), 1.0)
    assert math.isclose(cosine_similarity([1.0, 0.0], [0.0, 3.0]), 0.0,
                        abs_tol=1e-12)
    assert math.isclose(cosine_similarity([1.0, 2.0], [-1.0, -2.0]), -1.0)

    # --- точный поиск: граничные случаи ---
    assert exact_top_k([1.0, 0.0], [[5.0, 0.0]], 1) == [0]          # база из одного
    assert exact_top_k([1.0, 0.0], [[1.0, 1.0], [1.0, 0.1]], 5) == [1, 0]  # k > базы

    # --- точный поиск: сверка с эталоном sorted()+math на случайных входах ---
    rng = random.Random(0)
    for _ in range(200):
        base = [[rng.gauss(0.0, 1.0) for _ in range(5)]
                for _ in range(rng.randint(1, 40))]
        query = [rng.gauss(0.0, 1.0) for _ in range(5)]
        k = rng.randint(1, len(base) + 2)
        assert exact_top_k(query, base, k) == _reference_top_k(query, base, k)

    # --- LSH-подпись: диапазон и инвариантность к масштабу ---
    planes = random_hyperplanes(6, 5, random.Random(2))
    assert len(planes) == 6 and all(len(p) == 5 for p in planes)
    vec = [0.5, -1.0, 2.0, 0.1, -0.3]
    sig = lsh_signature(vec, planes)
    assert 0 <= sig < 2 ** 6
    assert lsh_signature([2.0 * x for x in vec], planes) == sig

    # --- собственная хеш-таблица против эталона dict (мало слотов => коллизии) ---
    table = BucketHashTable(n_slots=8)
    reference: dict[int, list[int]] = {}
    rng = random.Random(1)
    for idx in range(300):
        signature = rng.randrange(64)
        table.add(signature, idx)
        reference.setdefault(signature, []).append(idx)
    for signature in range(64):
        assert table.get(signature) == reference.get(signature, [])

    # --- recall@k: полное совпадение, пустое пересечение, половина ---
    assert recall_at_k([1, 2, 3, 4], [1, 2, 3, 4]) == 1.0
    assert recall_at_k([1, 2, 3, 4], [5, 6, 7, 8]) == 0.0
    assert recall_at_k([1, 2, 3, 4], [1, 2, 9, 9]) == 0.5
    print("self_check: OK")


# ---------------------------------------------------------------------------
# 4. Эксперимент: время запроса и recall@k при разных m
#    (методика бенчмаркинга — docs/reproducibility.md)
# ---------------------------------------------------------------------------


def bench_per_query(fn, queries: list[Vector]) -> float:
    """Медиана времени одного запроса по REPEATS прогонам серии, с прогревом."""
    fn(queries[0])  # прогрев — не учитывается
    times = []
    for _ in range(REPEATS):
        t0 = time.perf_counter()
        for q in queries:
            fn(q)
        times.append((time.perf_counter() - t0) / len(queries))
    return statistics.median(times)

def _load_csv_vectors(path: str) -> list[Vector]:
    """CSV с заголовком и ID в первом столбце."""
    vectors: list[Vector] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader)  # заголовок
        for row in reader:
            if row:
                vectors.append([float(x) for x in row[1:]])
    return vectors


def _parse_int_id(s: str) -> int:
    """'vacancy_0042' -> 42, '42' -> 42."""
    if "_" in s:
        return int(s.split("_", 1)[1])
    return int(s)


def load_variant_data(variant: int):
    """Возвращает (vacancies, resumes, gt_dict, gt_k).
    gt_dict: dict[int, set[int]] — для каждого резюме множество «правильных» вакансий.
    gt_k: int — сколько вакансий в эталоне (обычно 8)."""
    base = "data/generated"
    vacancies = _load_csv_vectors(f"{base}/embeddings_vacancies.csv")
    resumes = _load_csv_vectors(f"{base}/embeddings_resumes.csv")

    with open(f"{base}/embeddings_ground_truth.json", encoding="utf-8") as f:
        raw_gt = json.load(f)

    gt_k = int(raw_gt.get("k", K))
    matches = raw_gt.get("matches", {})

    gt: dict[int, set[int]] = {}
    for resume_key, vac_list in matches.items():
        try:
            r_idx = _parse_int_id(resume_key)
        except (ValueError, IndexError):
            continue
        gt[r_idx] = set()
        for v in vac_list:
            try:
                gt[r_idx].add(_parse_int_id(v))
            except (ValueError, IndexError):
                pass

    print(f"  ground_truth: {len(gt)} резюме, k={gt_k} вакансий в эталоне")
    return vacancies, resumes, gt, gt_k

def run_experiment(seed: int) -> None:
    variant = seed - 30
    rng = random.Random(seed)

    # Загрузка данных варианта
    try:
        vacancies, resumes, gt_dict, gt_k = load_variant_data(variant)
        print(f"Загружены данные варианта {variant}: "
              f"{len(vacancies)} вакансий, {len(resumes)} резюме")
    except FileNotFoundError:
        print(f"Файлы варианта {variant} не найдены, синтетические данные")
        vacancies = make_clustered_vectors(rng, 5_000)
        resumes = make_clustered_vectors(rng, 100)
        gt_dict, gt_k = None, K

    # Точный поиск
    exact_answers = [exact_top_k(q, vacancies, K) for q in resumes]

    # Сверка с эталоном: все «правильные» вакансии должны попасть в наш top-K
    # Сверка: 1) реализация против независимого эталона, 2) семантика против gt
    if gt_dict is not None:
        rng_check = random.Random(seed)
        sample = rng_check.sample(range(len(resumes)), min(100, len(resumes)))
        assert all(exact_top_k(resumes[i], vacancies, K) ==
                   _reference_top_k(resumes[i], vacancies, K) for i in sample)
        print("Точный поиск совпадает с эталонной реализацией на данных варианта")

        ok = 0
        for r_idx, gt_vacs in gt_dict.items():
            if r_idx >= len(resumes) or not gt_vacs:
                continue
            q = resumes[r_idx]
            border = min(cosine_similarity(q, vacancies[v]) for v in gt_vacs)
            if all(cosine_similarity(q, vacancies[v]) >= border
                   for v in exact_answers[r_idx]):
                ok += 1
        print(f"Семантическая сверка: {ok}/{len(gt_dict)} резюме — "
              f"top-{K} не выходит за пределы профессии эталона")

    t_exact = bench_per_query(lambda q: exact_top_k(q, vacancies, K), resumes)
    print(f"линейный скан:  t = {t_exact * 1e3:8.3f} мс/запрос   recall@{K} = 1.000")

    # LSH эксперимент
    m_values, lsh_times, lsh_recalls = [], [], []
    print(f"\n{'m':>4} | {'t, мс':>10} | {'recall@' + str(K)}")
    print("-" * 32)

    for m in M_BITS:
        m_values.append(m)
        planes = random_hyperplanes(m, DIM, rng)
        table = BucketHashTable()
        for j, v in enumerate(vacancies):
            table.add(lsh_signature(v, planes), j)

        t_lsh = bench_per_query(
            lambda q: lsh_top_k(q, vacancies, K, planes, table), resumes)
        lsh_times.append(t_lsh * 1e3)

        recall = statistics.fmean(
            recall_at_k(exact_answers[i],
                        lsh_top_k(q, vacancies, K, planes, table))
            for i, q in enumerate(resumes))
        lsh_recalls.append(recall)
        print(f"{m:>4} | {t_lsh * 1e3:10.3f} | {recall:.3f}")

    # Построение графика
    fig, ax1 = plt.subplots(figsize=(9, 5))
    ax1.plot(m_values, lsh_times, 'tab:blue', marker='o', linewidth=2, label='Время (мс)')
    ax1.set_xlabel('Число гиперплоскостей m')
    ax1.set_ylabel('Время запроса, мс', color='black')
    ax1.tick_params(axis='y', labelcolor='black')

    ax2 = ax1.twinx()
    ax2.plot(m_values, lsh_recalls, 'tab:red', marker='s', linewidth=2, label=f'recall@{K}')
    ax2.set_ylabel(f'recall@{K}', color='black')
    ax2.set_ylim(0.0, 1.05)
    ax2.tick_params(axis='y', labelcolor='black')

    # Легенда (чтобы было понятно, какая кривая к какой оси)
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc='best')

    plt.title(f'Время и полнота LSH (вариант {variant})')
    plt.grid(True, alpha=0.3, axis='both')
    fig.tight_layout()

    plot_file = f"lsh_benchmark_variant_{variant}.png"
    plt.savefig(plot_file, dpi=150, bbox_inches='tight')
    print(f"\n График сохранён: {plot_file}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--variant", type=int, required=True, help="номер варианта")
    args = ap.parse_args()
    seed = 30 + args.variant  # см. docs/reproducibility.md
    random.seed(seed)
    self_check()
    run_experiment(seed)


if __name__ == "__main__":
    main()
