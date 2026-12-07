from tests.test_related import make, official


def page(client, **params):
    r = client.get("/api/leads", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_one_row_per_number_and_blank_numbers_stay_alone(client, db):
    low = make(db, "1", "Low", phone="(555) 123-4567", fit_score=10)
    top = make(db, "2", "Top", phone="1-555-123-4567", fit_score=90)
    make(db, "3", "No phone", fit_score=50)
    make(db, "4", "Empty", phone="", fit_score=40)
    make(db, "5", "No digits", phone="n/a", fit_score=30)
    got = page(client, group="phone")
    assert [x["name"] for x in got["items"]] == ["Top", "No phone", "Empty", "No digits"]
    assert (got["total"], got["lead_total"]) == (4, 5)
    assert sorted(got["items"][0]["group_ids"]) == sorted([str(low.id), str(top.id)])
    assert got["items"][1]["group_ids"] == [got["items"][1]["id"]]
    asc = page(client, group="phone", sort="name", order="asc")
    assert "Low" in [x["name"] for x in asc["items"]] and "Top" not in [x["name"] for x in asc["items"]]


def test_filters_apply_before_grouping_and_paging_counts_rows(client, db):
    make(db, "1", "A", phone="5551234567", fit_score=90)
    make(db, "2", "B", phone="5551234567", fit_score=10)
    make(db, "3", "C", phone="5559999999", fit_score=80)
    got = page(client, group="phone", min_score=50)
    assert [len(x["group_ids"]) for x in got["items"]] == [1, 1] and got["lead_total"] == 2
    second = page(client, group="phone", page_size=1, page=2)
    assert [x["name"] for x in second["items"]] == ["C"] and (second["total"], second["lead_total"]) == (2, 3)
    past = page(client, group="phone", page=9)
    assert past["items"] == [] and (past["total"], past["lead_total"]) == (2, 3)


def test_phone_key_lists_a_group_and_flat_list_is_unchanged(client, db):
    make(db, "1", "A", phone="(555) 123-4567")
    make(db, "2", "B", phone="1 555 123 4567")
    make(db, "3", "C", phone="5559999999")
    assert sorted(x["name"] for x in page(client, phone_key="5551234567")["items"]) == ["A", "B"]
    flat = page(client)
    assert (flat["total"], flat["lead_total"]) == (3, 3) and all(x["group_ids"] == [] for x in flat["items"])


def test_same_official_lists_every_other_lead(client, db):
    a = make(db, "0", "Alpha")
    official(db, a, "Jane", "Doe")
    for i in range(1, 26):
        official(db, make(db, str(i), f"Org {i:02}", phone="5550000000"), " jane", "DOE ")
    official(db, make(db, "99", "Staff only"), "Jane", "Doe", role="staff")
    got = client.get(f"/api/leads/{a.id}/same-official").json()
    assert len(got) == 25 and got[0]["name"] == "Org 01" and got[0]["phone"] == "5550000000"
    assert client.get(f"/api/leads/{make(db, '100', 'Nobody').id}/same-official").json() == []
    assert client.get("/api/leads/00000000-0000-0000-0000-000000000000/same-official").status_code == 404


def test_every_sort_and_search_works_grouped(client, db):
    a = make(db, "1", "Alpha", phone="5551234567", website="https://a.com")
    official(db, a, "Jane", "Doe")
    make(db, "2", "Beta", phone="5551234567")
    for sort in ("score", "name", "updated", "follow_up", "email", "website"):
        for order in ("asc", "desc"):
            got = page(client, group="phone", sort=sort, order=order)
            assert (got["total"], got["lead_total"]) == (1, 2), (sort, order)
    got = page(client, group="phone", q="jane doe")
    assert [x["name"] for x in got["items"]] == ["Alpha"] and got["lead_total"] == 1


def test_number_owners_ignore_filters_closed_leads_and_the_row_itself(client, db):
    make(db, "1", "Free", phone="(555) 123-4567", fit_score=90)
    make(db, "2", "Hidden", phone="1-555-123-4567", fit_score=10, owner="Usman", crm_status="in_progress")
    make(db, "3", "Closed", phone="5551234567", owner="Sara", crm_status="do_not_contact")
    make(db, "4", "Blank", phone="", owner="Ali")
    make(db, "5", "Also blank", phone="")
    for params in ({"group": "phone", "min_score": 50}, {"owner": "none", "min_score": 50}):
        assert page(client, **params)["items"][0]["number_owners"] == ["Usman"], params
    rows = {x["name"]: x["number_owners"] for x in page(client)["items"]}
    assert rows["Hidden"] == [] and rows["Also blank"] == [] and rows["Closed"] == ["Usman"]
