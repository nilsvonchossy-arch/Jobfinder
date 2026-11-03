from src.filters import (
    build_exclude_regex, clean_title, dedup_in_run, excluded_word, normalize_company,
    normalize_title, normalize_url, title_company_key,
)
from src.models import Job


def job(title, company="ACME GmbH", url="https://example.com/job/1", desc=""):
    return Job(title=title, company=company, location="Wien", url=url, site="test", description=desc)


class TestExclude:
    pattern = build_exclude_regex(["Senior", "Lead", "Head of"])

    def test_matches_whole_word_case_insensitive(self):
        assert excluded_word("SENIOR Data Analyst", self.pattern) == "SENIOR"
        assert excluded_word("Team Lead Sales", self.pattern) == "Lead"

    def test_no_partial_word_match(self):
        assert excluded_word("Leadership Program Intern", self.pattern) is None
        assert excluded_word("Seniorenbetreuung Werkstudent", self.pattern) is None

    def test_multi_word_phrase(self):
        assert excluded_word("Head  of Marketing", self.pattern) is not None
        assert excluded_word("Head Chef", self.pattern) is None

    def test_empty_list_excludes_nothing(self):
        assert excluded_word("Senior Dev", build_exclude_regex([])) is None


class TestNormalize:
    def test_title_gender_suffixes_removed(self):
        assert normalize_title("Werkstudent Data (m/w/d)") == "werkstudent data"
        assert normalize_title("Werkstudent Data (w/m/x)") == "werkstudent data"
        assert normalize_title("Werkstudent Data m/f/d") == "werkstudent data"
        assert normalize_title("Werkstudent Data (all genders)") == "werkstudent data"

    def test_umlauts(self):
        assert normalize_title("Praktikum Öffentlichkeitsarbeit") == "praktikum oeffentlichkeitsarbeit"

    def test_company_legal_forms(self):
        assert normalize_company("Raiffeisen Bank International AG") == "raiffeisen bank international"
        assert normalize_company("ACME GmbH") == normalize_company("acme")

    def test_linkedin_url_variants(self):
        a = "https://at.linkedin.com/jobs/view/werkstudent-data-at-acme-4486893058?trk=public_jobs&refId=abc"
        b = "https://www.linkedin.com/jobs/view/4486893058"
        assert normalize_url(a) == normalize_url(b) == "linkedin:4486893058"

    def test_indeed_url(self):
        assert normalize_url("https://at.indeed.com/viewjob?jk=17943b3a21015f32&from=serp") == "indeed:17943b3a21015f32"

    def test_tracking_params_removed(self):
        a = normalize_url("https://Example.com/jobs/42/?utm_source=x&id=5")
        b = normalize_url("https://example.com/jobs/42?id=5")
        assert a == b

    def test_title_company_key_ignores_noise(self):
        assert title_company_key("Werkstudent Data (m/w/d)", "ACME GmbH") == \
            title_company_key("werkstudent data", "Acme")
        assert title_company_key("Werkstudent Data", "ACME") != title_company_key("Werkstudent Sales", "ACME")


class TestDedupInRun:
    def test_same_url_deduped(self):
        jobs = [job("A", url="https://x.com/1"), job("B", company="Other", url="https://x.com/1")]
        assert len(dedup_in_run(jobs)) == 1

    def test_same_title_company_on_two_boards(self):
        a = job("Werkstudent BI (m/w/d)", "ACME GmbH", "https://www.linkedin.com/jobs/view/1", desc="kurz")
        b = job("Werkstudent BI", "ACME", "https://at.indeed.com/viewjob?jk=abc", desc="viel längere Beschreibung")
        result = dedup_in_run([a, b])
        assert len(result) == 1
        assert result[0].description == "viel längere Beschreibung"  # längere Beschreibung gewinnt

    def test_different_jobs_kept(self):
        jobs = [job("A", url="https://x.com/1"), job("B", url="https://x.com/2")]
        assert len(dedup_in_run(jobs)) == 2


def test_clean_title_collapses_repeated_title():
    t = "Studentenjob (w/m/x) - Wholesale Clients DACH (20 h/Woche) Studentenjob (w/m/x) - Wholesale Clients DACH (20 h/Woche) Fondmanagement"
    assert clean_title(t) == "Studentenjob (w/m/x) - Wholesale Clients DACH (20 h/Woche)"
    assert clean_title("Data Analyst Data Analyst") == "Data Analyst"
    assert clean_title("Praktikum im Bereich Controlling") == "Praktikum im Bereich Controlling"
    assert clean_title("  Werkstudent   BI ") == "Werkstudent BI"


class TestRemote:
    def rjob(self, location, desc, remote_search=True):
        j = job("Werkstudent KI", desc=desc)
        j.location, j.from_remote_search = location, remote_search
        return j

    def test_fully_remote_phrases(self):
        from src.filters import is_fully_remote
        for d in ["Die Stelle ist 100% remote.", "Fully remote team", "Du arbeitest ortsunabhängig",
                  "deutschlandweit remote möglich", "Remote aus ganz Österreich", "Wir sind remote-first"]:
            assert is_fully_remote(self.rjob("Berlin", d)), d
        for d in ["1 Tag Homeoffice pro Woche", "hybrides Arbeiten in Bremen", ""]:
            assert not is_fully_remote(self.rjob("Bremen", d)), d

    def test_remote_ok(self):
        from src.filters import remote_ok
        home = ["Vienna", "Wien"]
        assert remote_ok(self.rjob("Vienna, Austria", "vor Ort"), home)          # Heimatort immer ok
        assert remote_ok(self.rjob("Berlin, Germany", "100 % remote"), home)
        assert not remote_ok(self.rjob("Bremen, Germany", "2 Tage Homeoffice"), home)
        assert remote_ok(self.rjob("Graz", "vor Ort", remote_search=False), home)  # normale Suche unberührt
