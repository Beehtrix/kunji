"""Hindi (हिन्दी) text.

Terms follow the Hindi website pages (site-src/pages/*.hi.html): "chat", "model", "provider",
"prompt" and "key" are written the way people say them, in Devanagari or in Latin script as the
site does. Commands, flags, `provider:model` names and "kunji" stay in English.

Draft: needs a review by a native speaker before it is relied on.
"""

MESSAGES: dict[str, str] = {
    "picker.hint": "(\u2191/\u2193 enter · ctrl+c वापस)",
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
    "home.bye": "अलविदा",
    "project.using": "{name} इस्तेमाल हो रही है ({tokens} tokens)",
    "project.truncated": "{name} {kb} KB से बड़ी है; सिर्फ़ पहले {kb} KB इस्तेमाल होंगे।",
    "project.none": (
        "कोई project निर्देश लोड नहीं हुए "
        "(इस folder या git root तक के parent folder में KUNJI.md या AGENTS.md)।"
    ),
    "project.edit_note": "फ़ाइल में बदलाव अगली chat में लागू होंगे। /system इन निर्देशों को बदल देता है।",
    # Chat toolbar
    "chat.ctx": "ctx",
    # Providers status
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

    "cap.refused": (
        "भेजा नहीं गया: --max-cost {limit} पार हो जाएगा। इस रन में अब तक {spent} खर्च हुआ है, "
        "और केवल यह इनपुट लगभग {estimate} का है।"
    ),
    "cap.refused_hint": "--max-cost बढ़ाएँ, या कम टेक्स्ट भेजें।",
    "cap.stopped": (
        "--max-cost की सीमा {limit} पर रोका गया (लगभग {spent} खर्च)। ऊपर का उत्तर अधूरा है।"
    ),
    "cap.unpriced": "{model} की कीमत पता नहीं है, इसलिए --max-cost लागू नहीं हो सकता।",
    "cap.unpriced_hint": (
        "[pricing] में कीमत जोड़ें (docs/CONFIG.md देखें), कीमत वाला मॉडल चुनें, या --max-cost हटाएँ।"
    ),
    "cap.exceeded": (
        "रन --max-cost की सीमा {limit} से ऊपर चला गया (लगभग {spent} खर्च)। ऊपर का उत्तर पूरा है।"
    ),
    "cap.invalid": "--max-cost 0 से बड़ी संख्या होनी चाहिए, जैसे 0.50।",
}
