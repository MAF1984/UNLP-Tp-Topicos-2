from waiting_room_app.domain.policy import WaitingRoomSettings, suggested_poll_ms


def test_valores_por_defecto_de_la_politica():
    settings = WaitingRoomSettings()

    assert (settings.admit_per_second, settings.max_active, settings.token_ttl_s) == (10, 100, 600)
    assert (settings.presence_timeout_s, settings.min_poll_interval_ms) == (60, 1000)


def test_la_espera_sugerida_es_monotona_y_esta_acotada():
    settings = WaitingRoomSettings()
    values = [suggested_poll_ms(position, settings, lambda: 0.5) for position in (1, 10, 100, 1000, 100_000)]

    assert values == sorted(values)
    assert values[0] == settings.poll_min_ms and values[-1] == settings.poll_max_ms


def test_el_jitter_no_supera_el_porcentaje_configurado():
    settings = WaitingRoomSettings()
    base = suggested_poll_ms(50, settings, lambda: 0.5)

    assert suggested_poll_ms(50, settings, lambda: 0.0) == round(base * (1 - settings.jitter))
    assert suggested_poll_ms(50, settings, lambda: 1.0) == round(base * (1 + settings.jitter))
