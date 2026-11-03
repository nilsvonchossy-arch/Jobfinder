from src.config import Config, RemoteSearch
from src.scrape import build_searches


def test_build_searches_location_and_remote():
    cfg = Config(search_terms=["KI", "Praktikum"], sites=["linkedin", "indeed"],
                 remote_search=RemoteSearch(locations=["Austria", "Germany"], terms=["AI Intern"], results_wanted=5))
    searches = build_searches(cfg)
    local = [s for s in searches if not s.remote]
    remote = [s for s in searches if s.remote]
    assert len(local) == 4 and {s.site for s in local} == {"linkedin", "indeed"}
    assert all(s.location == "Vienna, Austria" and s.distance == 20 for s in local)
    # Remote nur über LinkedIn (Indeed kann Remote + "letzte 24 h" nicht kombinieren)
    assert [(s.site, s.location, s.term) for s in remote] == [
        ("linkedin", "Austria", "AI Intern"), ("linkedin", "Germany", "AI Intern")]
    assert all(s.results_wanted == 5 and s.distance is None for s in remote)


def test_no_remote_search_without_linkedin():
    cfg = Config(search_terms=["KI"], sites=["indeed"], remote_search=RemoteSearch(terms=["AI Intern"]))
    assert all(not s.remote for s in build_searches(cfg))
