import pytest

from scripts.controlled_template_benchmark import schedule, summarize


def rows(ms):
    return {f"case-{i}": ms + i / 100 for i in range(60)}


def observations(rounds=4):
    result = []
    for pair, order in enumerate(schedule(rounds)):
        for side in order:
            result.append(
                {
                    "round": pair,
                    "side": side,
                    "cohorts": {
                        name: rows(100 if side == "reference" else 80)
                        for name in ("regression", "challenge")
                    },
                    "verified": True,
                }
            )
    return result


def test_order_balanced():
    assert schedule(4) == [("reference", "candidate"), ("candidate", "reference")] * 2


@pytest.mark.parametrize("rounds", [0, 1, 3, 7, True])
def test_invalid_rounds(rounds):
    with pytest.raises(ValueError):
        schedule(rounds)


def test_summary_preserves_raw_and_pairs():
    data = observations()
    report = summarize(data, 4)
    assert report["observations"] == data
    assert report["cohorts"]["regression"]["paired_count"] == 240
    assert 0.79 < report["cohorts"]["regression"]["ratio_p50"] < 0.81
    assert report["timing_is_release_gate"] is False
    assert report["common_host_verified"] is False


@pytest.mark.parametrize("defect", ["order", "missing", "unverified", "case", "nan", "zero"])
def test_reject_invalid_observation(defect):
    data = observations()
    if defect == "order":
        data[0], data[1] = data[1], data[0]
    elif defect == "missing":
        data.pop()
    elif defect == "unverified":
        data[0]["verified"] = False
    elif defect == "case":
        data[0]["cohorts"]["regression"]["other"] = data[0]["cohorts"]["regression"].pop("case-0")
    else:
        data[0]["cohorts"]["regression"]["case-0"] = float("nan") if defect == "nan" else 0
    with pytest.raises(ValueError):
        summarize(data, 4)
