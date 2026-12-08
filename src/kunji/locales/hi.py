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
    # Google Vertex AI: credentials, doctor and errors
    "vertex.login": "gcloud या service account",
    "vertex.state.login": "साइन इन",
    "vertex.src.file_missing": "service account फ़ाइल नहीं मिली: {where}",
    "vertex.src.file": "{where} में दी गई service account फ़ाइल इस्तेमाल हो रही है",
    "vertex.src.none": "Google credentials नहीं हैं: gcloud इंस्टॉल नहीं है",
    "vertex.src.gcloud": "आपके gcloud लॉगिन का इस्तेमाल हो रहा है",
    "doctor.vertex.ok": "Vertex AI credentials",
    "doctor.vertex.fail": "Vertex AI credentials नहीं हैं",
    "doctor.vertex.fix": "चलाएँ: gcloud auth login",
    "doctor.vertex.fix_file": "providers.vertex.credentials सेटिंग ठीक करें",
    "vertex.sa.read": "service account फ़ाइल पढ़ी नहीं जा सकी",
    "vertex.sa.read_hint": (
        "इसे पढ़ा नहीं जा सका ({error})। GOOGLE_APPLICATION_CREDENTIALS को पढ़ने योग्य फ़ाइल पर "
        "सेट करें, या चलाएँ: gcloud auth login"
    ),
    "vertex.sa.json": "service account फ़ाइल मान्य JSON नहीं है",
    "vertex.sa.fresh_key": "Google Cloud console से नई key डाउनलोड करें",
    "vertex.sa.not_key": ("यह फ़ाइल Google service account नहीं है, या इसमें private_key नहीं है"),
    "vertex.sa.not_key_hint": "Google Cloud console से नई JSON key डाउनलोड करें",
    "vertex.sa.private_key": "service account फ़ाइल की private key इस्तेमाल लायक नहीं है",
    "vertex.sa.not_rsa": "service account key RSA key नहीं है",
    "vertex.token.unreachable": "Google के token endpoint तक नहीं पहुँच सके: {detail}",
    "vertex.token.rejected": "Google ने service account अस्वीकार किया ({status})",
    "vertex.token.rejected_hint": "देखें कि account के पास Vertex AI User role है",
    "vertex.gcloud.none": "gcloud इंस्टॉल नहीं है",
    "vertex.gcloud.none_hint": (
        "Google Cloud CLI इंस्टॉल करें (gcloud auth login), या GOOGLE_APPLICATION_CREDENTIALS को "
        "service account फ़ाइल पर सेट करें"
    ),
    "vertex.gcloud.run": "gcloud चलाया नहीं जा सका ({error})",
    "vertex.gcloud.run_hint": (
        "Google Cloud CLI इंस्टॉल करें, या GOOGLE_APPLICATION_CREDENTIALS को service account "
        "फ़ाइल पर सेट करें"
    ),
    "vertex.gcloud.token": "gcloud ने access token नहीं दिया",
    "vertex.gcloud.token_hint": "चलाएँ: gcloud auth login",
    "vertex.project.unset": "Vertex AI के लिए कोई Google Cloud project सेट नहीं है",
    "vertex.project.unset_hint": "इसे सेट करें: kunji config set providers.vertex.project <id>",
    "vertex.base_url.insecure": "Vertex base URL में https होना चाहिए",
    "vertex.base_url.insecure_hint": (
        "https:// वाला base URL इस्तेमाल करें ताकि access token सादे text में न जाए"
    ),
    "vertex.refused": "{name} ने request अस्वीकार की ({status})",
    "vertex.refused_hint": ("देखें कि Vertex AI API चालू है और account के पास Vertex AI User role है"),
}
