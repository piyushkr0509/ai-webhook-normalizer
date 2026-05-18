from copy import deepcopy


def post_payload(client, payload):
    response = client.post("/webhooks/vendor", json=payload)
    assert response.status_code == 202, response.text
    return response.json()


def normalized_events(client):
    response = client.get("/normalized-events")
    assert response.status_code == 200
    return response.json()


def entities(client):
    response = client.get("/entities")
    assert response.status_code == 200
    return response.json()


def test_maersk_gate_in_classified_as_shipment_picked_up(client, samples):
    post_payload(client, samples["maersk_gate_in"])

    event = normalized_events(client)[0]
    assert event["event_type"] == "SHIPMENT"
    assert event["canonical_state"] == "PICKED_UP"
    assert event["entity_key"] == "SHIPMENT:MAEU240498712:MSKU7748112"


def test_malformed_json_returns_clean_400(client):
    response = client.post("/webhooks/vendor", content="{not-json", headers={"Content-Type": "application/json"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Malformed JSON payload"}


def test_maersk_vessel_departed_classified_as_shipment_in_transit(client, samples):
    post_payload(client, samples["maersk_vessel_departed"])

    event = normalized_events(client)[0]
    assert event["event_type"] == "SHIPMENT"
    assert event["canonical_state"] == "IN_TRANSIT"


def test_out_of_order_shipment_does_not_downgrade_current_state(client, samples):
    post_payload(client, samples["maersk_vessel_departed"])
    post_payload(client, samples["maersk_gate_in"])

    entity = entities(client)[0]
    assert entity["current_state"] == "IN_TRANSIT"
    assert [item["accepted_as_current"] for item in entity["history"]] == [True, False]


def test_duplicate_payload_does_not_create_duplicate_normalized_event(client, samples):
    first = post_payload(client, samples["maersk_gate_in"])
    second = post_payload(client, samples["maersk_gate_in"])

    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert len(normalized_events(client)) == 1
    assert len(client.get("/events").json()) == 1


def test_global_freight_pay_invoice_raised_becomes_invoice_issued(client, samples):
    post_payload(client, samples["global_freight_pay_invoice_raised"])

    event = normalized_events(client)[0]
    assert event["event_type"] == "INVOICE"
    assert event["canonical_state"] == "ISSUED"
    assert event["entity_key"] == "INVOICE:GFP-INV-2026-Q2-08821"


def test_global_freight_pay_settled_in_full_becomes_invoice_paid(client, samples):
    post_payload(client, samples["global_freight_pay_settled"])

    event = normalized_events(client)[0]
    assert event["event_type"] == "INVOICE"
    assert event["canonical_state"] == "PAID"


def test_invoice_issued_after_paid_does_not_downgrade_state(client, samples):
    post_payload(client, samples["global_freight_pay_settled"])
    post_payload(client, samples["global_freight_pay_invoice_raised"])

    entity = entities(client)[0]
    assert entity["current_state"] == "PAID"
    assert [item["state"] for item in entity["history"]] == ["PAID", "ISSUED"]
    assert [item["accepted_as_current"] for item in entity["history"]] == [True, False]


def test_ocean_network_express_cargo_released_becomes_shipment_delivered(client, samples):
    post_payload(client, samples["one_cargo_released"])

    event = normalized_events(client)[0]
    assert event["event_type"] == "SHIPMENT"
    assert event["canonical_state"] == "DELIVERED"
    assert event["occurred_at"] == "2026-04-28T09:42:00"


def test_marine_traffic_advisory_is_unclassified_and_does_not_create_entity(client, samples):
    post_payload(client, samples["marine_traffic_advisory"])

    event = normalized_events(client)[0]
    assert event["event_type"] == "UNCLASSIFIED"
    assert event["canonical_state"] is None
    assert entities(client) == []


def test_european_amount_parses_currency_and_decimal(client, samples):
    payload = deepcopy(samples["global_freight_pay_invoice_raised"])
    payload["event_id"] = "gfp-inv-eur-format"
    post_payload(client, payload)

    event = normalized_events(client)[0]
    invoice = event["normalized"]["invoice"]
    assert invoice["currency"] == "EUR"
    assert invoice["amount_decimal"] == 24350.75
    assert invoice["line_items"][0]["amount"] == 21000.0
