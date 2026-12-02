"""Hindi (हिन्दी) text.

Terms follow the Hindi website pages (site-src/pages/*.hi.html): "chat", "model", "provider",
"prompt" and "key" are written the way people say them, in Devanagari or in Latin script as the
site does. Commands, flags, `provider:model` names and "kunji" stay in English.

Draft: needs a review by a native speaker before it is relied on.
"""

MESSAGES: dict[str, str] = {
    "picker.hint": "(↑/↓ enter · ctrl+c वापस)",
    "home.tagline": "आपकी keys · हर मॉडल · एक टर्मिनल",
    "home.header.default_model": "डिफ़ॉल्ट मॉडल",
    "home.header.provider": "प्रोवाइडर",
    "home.header.providers": "कुल प्रोवाइडर",
    "home.header.today": "आज",
    "home.header.state": "स्थिति",
    "home.header.not_set": "सेट नहीं",
    "home.state.ready": "तैयार",
    "home.state.setup": "सेटअप",
    "home.welcome": (
        "स्वागत है! शुरू करने के लिए अपना पहला प्रोवाइडर जोड़िए। मुफ़्त विकल्प: Groq, Gemini या Ollama (लोकल)।"
    ),
    "home.menu.question": "आप क्या करना चाहेंगे?",
    "home.menu.add_provider": "प्रोवाइडर जोड़ें",
    "home.menu.add_provider_note": "यहाँ से शुरू करें",
    "home.menu.new_chat": "नई चैट शुरू करें",
    "home.menu.continue": "आख़िरी चैट जारी रखें",
    "home.menu.history": "सेव की हुई चैट खोलें",
    "home.menu.prompt": "सेव किया प्रॉम्प्ट चलाएँ",
    "home.menu.compare": "मॉडल की तुलना करें",
    "home.menu.model": "डिफ़ॉल्ट मॉडल बदलें",
    "home.menu.providers": "प्रोवाइडर और keys",
    "home.menu.usage": "इस्तेमाल और बजट",
    "home.menu.settings": "सेटिंग्स",
    "home.menu.doctor": "सेटअप जाँचें (doctor)",
    "home.menu.upgrade": "kunji अपग्रेड करें",
    "home.menu.upgrade_note": "{version} तैयार है",
    "home.menu.exit": "बाहर निकलें",
    "do.question": "क्या यह कमांड चलाएँ?",
    "do.choice.run": "चलाएँ",
    "do.choice.run_twice": "चलाएँ (एक बार और पूछेगा)",
    "do.choice.edit": "बदलें",
    "do.choice.cancel": "रद्द करें",
    "do.confirm_word": "यह ख़तरनाक लग रहा है। चलाने के लिए run लिखें, कुछ और लिखने पर रद्द होगा",
    "do.card.title": "सुझाई गई कमांड",
    "do.card.command": "कमांड",
    "do.card.shell": "शेल",
    "do.card.why": "यह क्या करती है",
    "do.card.risk": "जोखिम",
    "do.card.checks": "जाँच",
    "do.risk.none": "पहचाना नहीं गया, ध्यान से पढ़ें",
    "do.unknown": "इसे जाँचा नहीं जा सका, इसे ख़तरनाक मानें।",
    "do.thinking": "कमांड सोच रहा हूँ…",
    "do.empty_reply": "(मॉडल ने कोई टेक्स्ट नहीं भेजा)",
    "do.no_command": "उस जवाब में कोई काम की कमांड नहीं थी। कुछ नहीं चला। दोबारा लिखकर देखें।",
    "do.dry_run": "ड्राई रन: कुछ नहीं चला।",
    "do.cancelled": "रद्द किया। कुछ नहीं चला।",
    "do.unchanged": "कोई बदलाव नहीं हुआ।",
    "do.one_line": "कमांड एक ही लाइन की होनी चाहिए, बिना कंट्रोल कैरेक्टर के।",
    "do.privacy": (
        "मॉडल को भेजा जाता है: आपका अनुरोध, शेल और OS के नाम, यह फ़ोल्डर और आपका होम फ़ोल्डर। "
        "फ़ोल्डर बंद करें: kunji config set do.share_cwd false"
    ),
    "do.privacy_no_cwd": "मॉडल को भेजा जाता है: आपका अनुरोध और शेल व OS के नाम।",
    "do.run.not_found": "{shell} में कमांड नहीं मिली। हो सकता है मॉडल ने ऐसा टूल चुना जो आपके पास नहीं है।",
    "do.run.signal": "{seconds} बाद सिग्नल {signal} से बंद हुई",
    "do.run.not_started": "{shell} शुरू नहीं हो सका: {error}",
    "do.menu": "विवरण से कमांड चलाएँ",
    "home.bye": "अलविदा",
    "project.using": "{name} इस्तेमाल हो रही है ({tokens} tokens)",
    "project.truncated": "{name} {kb} KB से बड़ी है; सिर्फ़ पहले {kb} KB इस्तेमाल होंगे।",
    "project.none": (
        "कोई project निर्देश लोड नहीं हुए "
        "(इस folder या git root तक के parent folder में KUNJI.md या AGENTS.md)।"
    ),
    "project.edit_note": "फ़ाइल में बदलाव अगली chat में लागू होंगे। /system इन निर्देशों को बदल देता है।",
    "chat.ctx": "ctx",
    "providers.status.title": "Provider की स्थिति",
    "providers.status.none": "जाँचने के लिए कोई provider नहीं। जोड़ें: kunji keys add",
    "providers.status.col.provider": "Provider",
    "providers.status.col.status": "स्थिति",
    "providers.status.col.latency": "देरी",
    "providers.status.col.reason": "कारण",
    "providers.status.no_key": "key नहीं है",
    "providers.status.key_rejected": "key अस्वीकार",
    "providers.status.rate_limited": "rate limit",
    "providers.status.server_error": "server में गड़बड़ी",
    "providers.status.timeout": "timeout",
    "providers.status.http_error": "त्रुटि",
    "providers.status.unreachable": "पहुँच नहीं हुई",
}
