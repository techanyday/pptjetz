"""SEO content-page metadata shared by routes, templates, sitemap, and llms.txt.

This module is intentionally data-only: it does not change deck generation. It gives
public content pages one place to drive answer-first copy, last-updated dates, key
facts, FAQ structured data, and HowTo structured data.
"""

from __future__ import annotations

LAST_UPDATED = "2026-12-07"
SITE_URL = "https://pptjet.com"

COMMON_KEY_FACTS = [
    "Free to start, with no sign-in required to create a deck.",
    "Unlimited drafts and exports are supported.",
    "Exports are editable .pptx PowerPoint files.",
    "Every PPTJet deck includes speaker notes on every slide.",
    "No watermark is added to exported decks.",
    "Visual slides can use Pexels imagery when images are included.",
]

# path -> (template, priority)
PAGE_SPECS = [
    ("/", "index.html", 1.0),
    ("/about", "about_us.html", 0.7),
    ("/ai-business-presentation-generator", "ai_business_presentation_generator.html", 0.8),
    ("/ai-powerpoint-generator", "ai_powerpoint_generator.html", 0.8),
    ("/ai-ppt-maker", "ai_ppt_maker.html", 0.8),
    ("/ai-presentation-builder-free-unlimited", "ai_presentation_builder_free_unlimited.html", 0.8),
    ("/ai-presentation-generator", "ai_presentation_generator.html", 0.9),
    ("/ai-presentation-generator-for-analysts", "ai_presentation_generator_for_analysts.html", 0.8),
    ("/ai-presentation-generator-for-consultants", "ai_presentation_generator_for_consultants.html", 0.8),
    ("/ai-presentation-generator-for-executives", "ai_presentation_generator_for_executives.html", 0.8),
    ("/ai-presentation-generator-for-product-managers", "ai_presentation_generator_for_product_managers.html", 0.8),
    ("/ai-presentation-generator-for-sales-teams", "ai_presentation_generator_for_sales_teams.html", 0.8),
    ("/ai-presentation-generator-for-students", "ai_presentation_generator_for_students.html", 0.9),
    ("/ai-presentation-generator-for-teachers", "ai_presentation_generator_for_teachers.html", 0.8),
    ("/ai-product-presentation-generator", "ai_product_presentation_generator.html", 0.8),
    ("/ai-roadmap-generator", "ai_roadmap_generator.html", 0.7),
    ("/ai-slide-generator-free-unlimited", "ai_slide_generator_free_unlimited.html", 0.8),
    ("/ai-technical-presentation-generator", "ai_technical_presentation_generator.html", 0.8),
    ("/architecture-diagram-generator", "architecture_diagram_generator.html", 0.7),
    ("/best-ai-presentation-generators-2026", "best_ai_presentation_generators_2026.html", 0.9),
    ("/best-free-ai-presentation-makers-no-watermark", "best_free_ai_presentation_makers_no_watermark.html", 0.9),
    ("/blog", "blog_index.html", 0.7),
    ("/board-presentation-generator", "board_presentation_generator.html", 0.8),
    ("/convert-text-to-powerpoint", "convert_text_to_powerpoint.html", 0.8),
    ("/create-slides-with-ai-free", "create_slides_with_ai_free.html", 0.8),
    ("/create-timeline-slides-with-ai", "create_timeline_slides_with_ai.html", 0.7),
    ("/export-to-pptx", "export_to_pptx.html", 0.8),
    ("/faq", "faq.html", 0.7),
    ("/free-ai-deck-generator", "free_ai_deck_generator.html", 0.8),
    ("/free-ai-powerpoint-generator", "free_ai_powerpoint_generator.html", 0.8),
    ("/free-ai-powerpoint-maker-unlimited", "free_ai_powerpoint_maker_unlimited.html", 0.8),
    ("/free-ai-ppt-generator", "free_ai_ppt_generator.html", 0.8),
    ("/free-ai-ppt-maker-online", "free_ai_ppt_maker_online.html", 0.8),
    ("/free-ai-presentation-generator", "free_ai_presentation_generator.html", 0.9),
    ("/free-ai-presentation-maker", "free_ai_presentation_maker.html", 0.8),
    ("/free-ai-presentation-maker-unlimited", "free_ai_presentation_maker_unlimited.html", 0.8),
    ("/free-ai-slide-generator", "free_ai_slide_generator.html", 0.8),
    ("/free-ai-slides-generator", "free_ai_slides_generator.html", 0.8),
    ("/free-ai-slides-generator-online", "free_ai_slides_generator_online.html", 0.8),
    ("/free-ai-slideshow-generator", "free_ai_slideshow_generator.html", 0.7),
    ("/free-ai-tool-to-create-slides", "free_ai_tool_to_create_slides.html", 0.8),
    ("/free-powerpoint-generator", "free_powerpoint_generator.html", 0.8),
    ("/free-presentation-generator-ai", "free_presentation_generator_ai.html", 0.8),
    ("/free-unlimited-ai-presentation-generator", "free_unlimited_ai_presentation_generator.html", 0.8),
    ("/free-unlimited-slide-generator-ai", "free_unlimited_slide_generator_ai.html", 0.8),
    ("/generate-powerpoint-from-text", "generate_powerpoint_from_text.html", 0.8),
    ("/generate-presentation-from-outline", "generate_presentation_from_outline.html", 0.8),
    ("/generate-slides-from-text", "generate_slides_from_text.html", 0.8),
    ("/generate-slides-from-text-free-ai", "generate_slides_from_text_free_ai.html", 0.8),
    ("/how-it-works", "how_it_works.html", 0.8),
    ("/investor-pitch-deck-generator", "investor_pitch_deck_generator.html", 0.8),
    ("/kpi-dashboard-slides-generator", "kpi_dashboard_slides_generator.html", 0.7),
    ("/marketing-presentation-generator", "marketing_presentation_generator.html", 0.8),
    ("/pitch-deck-generator", "pitch_deck_generator.html", 0.8),
    ("/pptjet-vs-canva", "pptjet_vs_canva.html", 0.9),
    ("/pptjet-vs-gamma", "pptjet_vs_gamma.html", 0.9),
    ("/pptx-generator", "pptx_generator.html", 0.8),
    ("/presentation-generator-ai", "presentation_generator_ai.html", 0.8),
    ("/presentation-outline-generator", "presentation_outline_generator.html", 0.8),
    ("/project-status-update-presentation", "project_status_update_presentation.html", 0.7),
    ("/risk-matrix-generator", "risk_matrix_generator.html", 0.7),
    ("/sales-deck-generator", "sales_deck_generator.html", 0.8),
    ("/startup-pitch-deck-generator", "startup_pitch_deck_generator.html", 0.8),
    ("/swot-analysis-generator", "swot_analysis_generator.html", 0.7),
    ("/training-presentation-generator", "training_presentation_generator.html", 0.8),
    ("/unlimited-ai-presentation-generator", "unlimited_ai_presentation_generator.html", 0.8),
    ("/unlimited-ai-slide-generator", "unlimited_ai_slide_generator.html", 0.8),
    ("/how-to-make-a-presentation-from-a-topic-in-2-minutes", "how_to_make_presentation_from_topic.html", 0.8),
    ("/who-is-pptjet-for", "who_is_pptjet_for.html", 0.7),
]

GENERIC_ANSWER = (
    "PPTJet is a free AI presentation generator. Paste a topic, notes, or outline "
    "and it builds an editable .pptx deck with structured slides; no sign-in is "
    "required to start."
)

ANSWER_OVERRIDES = {
    "/": (
        "PPTJet is a free AI presentation generator that turns a topic, notes, or "
        "outline into an editable .pptx deck. You can start creating slides without "
        "signing in, and exports are not watermarked."
    ),
    "/about": (
        "PPTJet is a free AI presentation generator focused on fast, structured "
        "slide creation and editable PowerPoint export. It is built for people who "
        "need a usable deck quickly without a design tool learning curve."
    ),
    "/blog": (
        "The PPTJet blog publishes practical guides on AI presentations, slide "
        "structure, PowerPoint export, and choosing the right generator for your "
        "use case."
    ),
    "/faq": (
        "PPTJet is free to use, supports unlimited presentation generation and "
        "exports, does not require sign-in to start, and exports editable .pptx "
        "files."
    ),
    "/how-it-works": (
        "PPTJet turns a topic or notes into an editable .pptx presentation by "
        "combining AI-generated structure with PowerPoint export. You can start "
        "without signing in and keep iterating on the deck."
    ),
    "/best-ai-presentation-generators-2026": (
        "The best AI presentation generator depends on whether you prioritize free "
        "unlimited output, visual design control, web-native sharing, or strict "
        "brand consistency. PPTJet is strongest for fast, free, editable .pptx "
        "decks; Canva and Beautiful.ai are stronger for design-heavy workflows."
    ),
    "/best-free-ai-presentation-makers-no-watermark": (
        "PPTJet is a free AI presentation maker with no watermark and unlimited "
        "exports. Canva, Gamma, and Tome have free tiers, but their no-watermark "
        "and export limits depend on the plan and assets used."
    ),
    "/pptjet-vs-canva": (
        "PPTJet is better for fast, free, unlimited .pptx generation; Canva is "
        "better for visual customization, brand assets, and design control."
    ),
    "/pptjet-vs-gamma": (
        "PPTJet is better for classic editable .pptx decks and unlimited free "
        "output; Gamma is better for web-native narrative presentations and fast "
        "browser sharing."
    ),
    "/convert-text-to-powerpoint": (
        "PPTJet converts text, notes, or an outline into an editable .pptx "
        "presentation. Paste your content, generate the slide structure, and "
        "export to PowerPoint."
    ),
    "/generate-presentation-from-outline": (
        "PPTJet turns an existing outline into a structured .pptx presentation. "
        "Paste your headings and bullets, generate the deck, then edit the export "
        "in PowerPoint."
    ),
    "/presentation-outline-generator": (
        "PPTJet generates a clear slide-by-slide presentation outline from a topic "
        "or notes. Use it to agree on structure first, then generate and export "
        "the full deck."
    ),
    "/create-timeline-slides-with-ai": (
        "PPTJet creates timeline-style slides from a topic, dates, or notes. "
        "Describe the sequence of events and export an editable .pptx deck."
    ),
    "/investor-pitch-deck-generator": (
        "PPTJet generates an investor pitch deck structure covering problem, "
        "solution, market, traction, and ask. Export the .pptx and add your real "
        "metrics before sending it to investors."
    ),
    "/pitch-deck-generator": (
        "PPTJet generates pitch deck slides from a startup description or outline. "
        "It is free to start, requires no sign-in, and exports editable .pptx "
        "files."
    ),
    "/startup-pitch-deck-generator": (
        "PPTJet generates startup pitch deck slides from your product description "
        "or outline. It is free to start, requires no sign-in, and exports "
        "editable .pptx files."
    ),
    "/how-to-make-a-presentation-from-a-topic-in-2-minutes": (
        "To make a presentation from a topic in about two minutes, enter a clear "
        "topic in PPTJet, choose the closest slide structure, generate the deck, "
        "then export the editable .pptx and tighten the key points."
    ),
    "/who-is-pptjet-for": (
        "PPTJet is for people who need a fast, free, editable .pptx presentation "
        "from a topic, notes, or outline. It is not the best fit if you need "
        "deep brand-design control or a fully collaborative online editor."
    ),
}

FAQ_OVERRIDES = {
    "/faq": [
        {"q": "Is PPTJet really free?", "a": "Yes! PPTJet is now free with unlimited presentations."},
        {"q": "Can I customize the slides?", "a": "Absolutely. You can export the presentation and edit it in Microsoft PowerPoint or Google Slides."},
        {"q": "Do I need to install anything?", "a": "No downloads or installations are required. PPTJet runs entirely in your browser."},
        {"q": "Are my ideas or data stored?", "a": "We do not store your presentation content. Your data remains private."},
        {"q": "How many slide themes are available?", "a": "Currently, we offer 4 professionally designed themes."},
        {"q": "Will more features be added soon?", "a": "Yes. We're working on image charts, brand kits, and analytics tools."},
        {"q": "Does it work on mobile?", "a": "PPTJet is optimised for desktop but also functions on mobile devices. You can generate presentations from your phone and view or edit them as long as you have a mobile PowerPoint-compatible app installed."},
        {"q": "Does PPTJet add speaker notes?", "a": "Yes. Every deck includes speaker notes on every slide, which you can edit in PowerPoint's notes pane."},
        {"q": "How do I contact support?", "a": "Email us at support@pptjet.com or use the live chat on our site."},
    ],
    "/board-presentation-generator": [
        {"q": "How long should a board deck be?", "a": "Usually shorter than teams expect; the stronger the summary and appendix split, the easier the meeting becomes."},
        {"q": "Can I still edit the generated deck?", "a": "Yes. PPTJet exports a standard PowerPoint file you can refine with actual numbers, appendix slides, and board notes."},
        {"q": "Is this useful outside formal board meetings?", "a": "Yes. The same structure works well for steering committees, leadership operating reviews, and investor updates."},
    ],
    "/convert-text-to-powerpoint": [
        {"q": "Can I convert long text into multiple slides?", "a": "Yes. Paste long text and the tool will generate a slide flow by grouping ideas into sections."},
        {"q": "Is the exported PowerPoint editable?", "a": "Yes. You can edit the exported PPTX in PowerPoint—titles, bullets, layout, and styling."},
        {"q": "Does it work for bullet points?", "a": "Yes. Bullet points work well for generating slide-ready sections and talking points."},
        {"q": "Is the tool free?", "a": "Yes. PPTJet is free and supports unlimited presentation generation."},
        {"q": "Does it work for business and academic presentations?", "a": "Yes. It is designed for business updates, proposals, reports, and school presentations."},
    ],
    "/generate-presentation-from-outline": [
        {"q": "Can I paste a simple bullet-point outline?", "a": "Yes. Bullet-point outlines work well—paste headings and bullets and the AI will structure them into slides."},
        {"q": "Will the AI change my outline?", "a": "It keeps your core structure, but can improve sequencing and clarity to make the deck presentation-ready."},
        {"q": "Can I edit the generated slides?", "a": "Yes. Export the PPTX and edit it in PowerPoint like any normal deck."},
        {"q": "Does this work for business and academic presentations?", "a": "Yes. It is designed for both professional deliverables and school presentations."},
        {"q": "Is the outline-to-presentation tool free?", "a": "Yes. PPTJet is free and supports unlimited presentation generation."},
    ],
    "/investor-pitch-deck-generator": [
        {"q": "What is an investor pitch deck?", "a": "An investor pitch deck is a short presentation that explains your company, the market opportunity, your product, traction, and the funding ask."},
        {"q": "What slides should be included in an investor pitch deck?", "a": "Most investor decks cover the problem, solution, market size, business model, competition, go-to-market, traction, financials, and the ask."},
        {"q": "Can I edit the generated pitch deck?", "a": "Yes. You export the deck and edit it in PowerPoint like a normal presentation—swap screenshots, adjust numbers, rewrite phrasing, and add your branding."},
        {"q": "Is this suitable for seed or Series A fundraising?", "a": "Yes. The structure works well for seed round fundraising and can also support a more detailed Series A pitch deck."},
        {"q": "Is the investor pitch deck generator free?", "a": "Yes. PPTJet is free and supports unlimited pitch deck generation; create and download decks without signing in."},
    ],
    "/how-to-make-a-presentation-from-a-topic-in-2-minutes": [
        {"q": "Can PPTJet really make a presentation in two minutes?", "a": "Yes, for a first draft. Enter a clear topic, generate the deck, and export the editable .pptx; plan a few extra minutes to review key claims."},
        {"q": "Do I need to sign in first?", "a": "No. You can start generating without an account and sign in later if you want saved history."},
        {"q": "Is the exported file editable?", "a": "Yes. PPTJet exports a standard .pptx file you can edit in PowerPoint, Google Slides, or Keynote."},
        {"q": "What should I include in the topic?", "a": "Include the audience, goal, and 3-5 key points if you know them; otherwise a short topic still produces a usable draft."},
    ],
    "/who-is-pptjet-for": [
        {"q": "Is PPTJet free?", "a": "Yes. PPTJet is free to start, supports unlimited drafts and exports, and does not require sign-in to begin."},
        {"q": "Is PPTJet good for students?", "a": "Yes. Students can use it for essays-to-slides, project updates, and practice presentations without paying for a design tool."},
        {"q": "Is PPTJet good for consultants or sales teams?", "a": "It is useful for fast first drafts and repeatable structures, but teams needing strict brand templates may still prefer a design-first tool."},
        {"q": "Does PPTJet add a watermark?", "a": "No. Exported decks are not watermarked."},
    ],
}

STEP_OVERRIDES = {
    "/how-to-make-a-presentation-from-a-topic-in-2-minutes": [
        {"name": "Enter a clear topic", "text": "Go to PPTJet and describe the presentation topic, audience, and goal in one or two sentences."},
        {"name": "Choose the slide structure", "text": "Pick the closest deck type or slide count so the generated outline matches your meeting or assignment."},
        {"name": "Generate the draft deck", "text": "Let PPTJet create the slide-by-slide structure, titles, and talking points from your input."},
        {"name": "Review and tighten key points", "text": "Check the claims, numbers, and order; remove anything that does not support the audience's decision."},
        {"name": "Export the editable .pptx", "text": "Download the PowerPoint file and make final wording, branding, and visual edits before presenting."},
    ],
}

KEY_FACT_OVERRIDES = {
    "/best-ai-presentation-generators-2026": [
        "PPTJet is free to start and does not require sign-in to create a deck.",
        "PPTJet exports editable .pptx files with no watermark.",
        "Canva is stronger for visual customization; Beautiful.ai is stronger for strict layout consistency.",
        "Gamma is stronger for web-native sharing; PPTJet is stronger for classic PowerPoint handoff.",
        "TODO: confirm current competitor pricing and free-tier limits before publishing exact figures.",
    ],
    "/best-free-ai-presentation-makers-no-watermark": [
        "PPTJet is free to start and does not require sign-in to create a deck.",
        "PPTJet exports editable .pptx files with no watermark.",
        "Canva, Gamma, and Tome have free tiers, but watermark and export limits are plan-dependent.",
        "TODO: confirm competitor watermark and export policies before publishing exact limits.",
    ],
    "/pptjet-vs-canva": [
        "PPTJet is free to start, unlimited, and exports editable .pptx files with no watermark.",
        "Canva offers broader design assets and brand controls but is more design-heavy for quick decks.",
        "TODO: confirm current Canva free-plan export and AI-feature limits before publishing exact figures.",
    ],
    "/pptjet-vs-gamma": [
        "PPTJet is free to start, unlimited, and exports editable .pptx files with no watermark.",
        "Gamma is stronger for web-native narrative decks and in-browser sharing.",
        "TODO: confirm current Gamma free-tier credits, export options, and watermark rules before publishing exact figures.",
    ],
    "/who-is-pptjet-for": [
        "PPTJet is free to start and does not require sign-in to create a deck.",
        "PPTJet exports editable .pptx files with no watermark.",
        "PPTJet is best for fast first drafts, students, consultants, and repeat deck creation.",
        "PPTJet is not the best fit for teams that require deep brand-template control or real-time collaborative editing.",
    ],
}


def _humanize(path: str) -> str:
    slug = path.strip("/").replace("-", " ").replace("_", " ")
    if not slug:
        return "PPTJet"
    slug = slug.replace("ai ", "AI ").replace(" ai ", " AI ")
    slug = slug.replace("ppt ", "PPT ").replace(" ppt ", " PPT ")
    slug = slug.replace("pptx", "PPTX")
    return slug[:1].upper() + slug[1:]


def _answer_for(path: str) -> str:
    return ANSWER_OVERRIDES.get(path, GENERIC_ANSWER)


def get_content_page(path: str) -> dict | None:
    """Return SEO metadata for a public content page, or None for app pages."""
    normalized = path.rstrip("/") or "/"
    spec = next((item for item in PAGE_SPECS if item[0] == normalized), None)
    if spec is None:
        return None

    page_path, template, priority = spec
    key_facts = KEY_FACT_OVERRIDES.get(page_path, COMMON_KEY_FACTS)
    speaker_fact = "Every PPTJet deck includes speaker notes on every slide."
    if speaker_fact not in key_facts:
        key_facts = [*key_facts, speaker_fact]
    return {
        "path": page_path,
        "url": SITE_URL + page_path,
        "template": template,
        "title": _humanize(page_path),
        "answer": _answer_for(page_path),
        "last_updated": LAST_UPDATED,
        "key_facts": key_facts,
        "faqs": FAQ_OVERRIDES.get(page_path),
        "steps": STEP_OVERRIDES.get(page_path),
        "priority": priority,
    }


def iter_content_pages():
    for page_path, _template, priority in PAGE_SPECS:
        yield get_content_page(page_path)
