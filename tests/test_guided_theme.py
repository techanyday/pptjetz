from app.services.guided.theme import theme_from_plan


def test_guided_theme_uses_model_visual_tokens():
    theme = theme_from_plan(
        {
            "style_guide": {
                "background_color": "#102030",
                "ink_color": "#F5F7FA",
                "muted_color": "#AABBCC",
                "primary_color": "#123456",
                "accent_color": "#FEDCBA",
                "display_font": "Aptos Display",
                "body_font": "Aptos",
            }
        },
        fallback_name="SLEEK",
    )
    assert theme.background == (16, 32, 48)
    assert theme.blue == (18, 52, 86)
    assert theme.rust == (254, 220, 186)
    assert theme.display_font == "Aptos Display"


def test_guided_theme_does_not_fall_back_to_editorial_sleek():
    theme = theme_from_plan({}, fallback_name="SLEEK")
    assert theme.background == (245, 247, 250)
    assert theme.display_font == "Aptos Display"
    assert theme.body_font == "Aptos"
