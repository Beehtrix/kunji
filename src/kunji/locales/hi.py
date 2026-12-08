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
    # Error cards: हर विफलता के लिए एक शीर्षक, और card के अपने labels
    "errors.try": "आज़माएँ",
    "errors.details": "विवरण",
    "errors.provider": "provider",
    "errors.model": "वह model",
    "errors.auth.title": "Key स्वीकार नहीं हुई",
    "errors.auth.reason": "{name} ने आपकी key नहीं स्वीकार की। kunji keys से जाँचें।",
    "errors.notfound.title": "Model नहीं मिला",
    "errors.notfound.reason": "{name} में {model} नहीं है।",
    "errors.notfound.close": "क्या आपका मतलब यह था: {matches}?",
    "errors.credits.title": "Credits खत्म",
    "errors.credits.reason": "{name} कहता है कि इस key के credits खत्म हैं या quota पूरा हो गया है।",
    "errors.rate.title": "Rate limit लग गई",
    "errors.rate.reason": "{name} अभी rate limit लगा रहा है।",
    "errors.rate.reason_wait": "{name} rate limit लगा रहा है। {wait} रुकें।",
    "errors.context.title": "बातचीत बहुत लंबी",
    "errors.context.reason": "{name} कहता है कि यह बातचीत model की सीमा से लंबी है।",
    "errors.timeout.title": "समय पर जवाब नहीं",
    "errors.timeout.reason": "{name} ने {seconds} s में जवाब नहीं दिया।",
    "errors.dns.title": "Server नहीं मिला",
    "errors.dns.reason": "{name} का नाम resolve नहीं हुआ। अपना network जाँचें।",
    "errors.proxy.title": "Proxy में दिक्कत",
    "errors.proxy.reason": "proxy ने {name} की request रोक दी।",
    "errors.network.title": "जुड़ नहीं सके",
    "errors.network.reason": "{name} तक पहुँच नहीं हुई।",
    "errors.server.title": "Provider में गड़बड़ी",
    "errors.server.reason": "{name} ने server error लौटाया।",
    "errors.other.title": "Request विफल",
    "errors.budget.title": "आज का budget खत्म",
    "errors.budget.reason": "{scope} का आज का budget खत्म है: {spent} / {limit}।",
}
