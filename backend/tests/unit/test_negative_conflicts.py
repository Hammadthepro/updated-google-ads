"""A negative keyword must never block one of the plan's own keywords (campaign/shared negatives: every group; group negatives: that group)."""
from app.services.validation import negative_conflicts


def _kw(group, text, mt="PHRASE", negative=False, resource="ad_group_criterion"):
    f = {"type": "KEYWORD", "keyword": {"text": text, "match_type": mt}, **({"negative": True} if negative else {})}
    if resource == "ad_group_criterion":
        f["ad_group"] = f"temp:{group}"
    return {"resource": resource, "op": "create", "fields": f}


def test_phrase_exact_and_broad_negatives_follow_google_matching_and_scope():
    ops = [_kw("1", "custom software development cost"), _kw("1", "software development company"), _kw("2", "google ads agency"),
           _kw(None, "cost", "PHRASE", True, "campaign_criterion"),             # blocks group 1's price keyword: reported
           _kw("2", "software development", "EXACT", True),                     # exact, and only group 2: blocks nothing
           _kw("1", "company development", "BROAD", True),                      # broad: all words in any order -> blocks group 1
           {"resource": "shared_criterion", "op": "create", "fields": {"keyword": {"text": "jobs", "match_type": "PHRASE"}}}]
    msgs = [e["message"] for e in negative_conflicts(ops)]
    assert len(msgs) == 2
    assert any("'cost'" in m and "custom software development cost" in m for m in msgs)
    assert any("'company development'" in m and "software development company" in m for m in msgs)


def test_price_research_is_purchase_intent_never_an_automatic_negative():
    from app.services import keyword_labels
    fn = next(getattr(keyword_labels, n) for n in ("label", "label_keyword", "classify") if hasattr(keyword_labels, n))
    for kw in ("custom software development cost", "google ads management pricing", "mobile app development price"):
        out = fn(kw, ["Custom Software Development", "Google Ads Management", "Mobile App Development"], [])
        assert (out[0] if isinstance(out, tuple) else out) != "IRRELEVANT", kw
    out = fn("software developer jobs", ["Custom Software Development"], [])
    assert (out[0] if isinstance(out, tuple) else out) == "IRRELEVANT"
