"""Offline release gates. No credentials, network access or production writes."""
from unittest import TestCase, main
from unittest.mock import patch
from ipaddress import ip_network
import copy
import json
from build import build, scrub, safe_url, prepare, fetch_facts
from cloud import Abort, as_json, log_deployment
from discovery import SUPPLEMENT, StoreRobots, check_robots
from monitor import match
from release import promote, parse_manifest
from verify import DOMAINS, SHOP, UA, ask, QUESTIONS, check_sources, review_answer, mcp

def row(i):
    return dict(published="true",category=None,source="manual",
                title=("ご来店の質問 " if i%2 else "Visit question ")+str(i),
                answer="Please contact the boutique in advance.",
                refs='["https://www.contevanou.com/pages/access"]')

def snapshot(n):
    return build([row(i) for i in range(n)],{h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS})

class Memory:
    def __init__(self):
        self.values={}
        self.writes=[]
    def write(self,key,data):
        self.writes.append(key)
        self.values[key]=data
    def read(self,key,optional=False):
        return self.values.get(key) if optional else self.values[key]

class Checks(TestCase):
    def test_real_booking_targets(self):
        from verify import booking_urls, check_booking_urls
        for lang,host in (("ja","www"),("en","en")):
            other = "en" if lang=="ja" else "ja"
            info = "https://" + host + ".contevanou.com/pages/visit-reservation"
            form = "https://reserve.contevanou.com/?lang=" + lang
            self.assertEqual(booking_urls("[予約]("+info+") " + form + "。",lang),(True,True))
            self.assertFalse(check_booking_urls(info,other,"visit"))
            self.assertFalse(check_booking_urls(form,lang,"visit"))
            self.assertFalse(check_booking_urls(info,lang,"direct"))
            self.assertFalse(check_booking_urls(form,other,"direct"))
            self.assertFalse(check_booking_urls(form+"x",lang,"direct"))
            self.assertFalse(check_booking_urls("https://example.org/pages/visit-reservation",lang,"visit"))
            self.assertTrue(check_booking_urls(info,lang,"appointment"))
            self.assertTrue(check_booking_urls(form,lang,"direct"))

    def test_inbound_prices_and_qualified_delivery(self):
        from build import LEGACY_SHIPPING, SHIPPING_TITLES
        rows=[row(i) for i in range(600)]
        rows[0].update(title=SHIPPING_TITLES[2],answer=LEGACY_SHIPPING[1][0])
        data=build(rows,{h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS})[1]
        for name,body in data.items():
            self.assertNotIn(b"the local equivalent",body)
            if name.startswith("en."):
                self.assertIn(b"JPY and include Japanese consumption tax",body)
                self.assertIn(b"For other destinations, contact the boutique before ordering",body)
                self.assertNotIn(b"Worldwide shipping",body)
        checks=next(q[3] for q in QUESTIONS if q[0]=="shipping")
        limited=("Worldwide shipping is available on request for eligible items. "
                 "Online checkout covers seven destinations. UPS and CITES restrictions apply to international orders.")
        self.assertFalse(review_answer(limited,"en",checks,"shipping"))
        self.assertTrue(review_answer(limited+" We ship worldwide.","en",checks,"shipping"))
        self.assertTrue(review_answer(limited+" Japan only.","en",checks,"shipping"))
        self.assertTrue(review_answer(limited.replace("on request ",""),"en",checks,"shipping"))
        jp = LEGACY_SHIPPING[0][1]
        self.assertFalse(review_answer(jp,"ja",checks,"shipping"))
        self.assertTrue(review_answer(jp+" 海外配送できません。","ja",checks,"shipping"))
        self.assertTrue(review_answer(jp+" すべての国に発送します。","ja",checks,"shipping"))

    def test_retired_questions_never_contribute_answers_or_links(self):
        rows = [row(i) for i in range(600)]
        origin = {h: ["https://" + SHOP + "/api/ucp/mcp", "2026-08-25"] for h in DOMAINS}
        baseline = build(rows, origin)
        retired = []
        for title, host in (
                ("コントワーヌでG-SHOCKを購入・試着できますか？", "www.contevanou.com"),
                ("Does CONTÉVANOU carry G-SHOCK watches in Tokyo?", "en.contevanou.com")):
            old = "https://" + host + "/collections"
            unique = "https://" + host + "/pages/retired-faq-only"
            retired.append(dict(row(601), title=title, answer="Retired answer.\n" + old,
                                refs=json.dumps([old, unique])))
        for published in ("true", "false"):
            for r in retired:
                r["published"] = published
            before = copy.deepcopy(retired)
            actual = build(rows + retired, origin)
            self.assertEqual(retired, before)
            self.assertEqual(actual, baseline)
            for data in actual[1].values():
                self.assertNotIn(b"G-SHOCK", data)
                self.assertNotIn(b"retired-faq-only", data)
        for r in retired:
            with self.assertRaisesRegex(Abort, "unapproved link"):
                prepare([dict(r, published="true", title=r["title"] + " changed")])
        with self.assertRaisesRegex(Abort, "retired brand"):
            build(rows + [dict(row(700), answer="https://en.contevanou.com/collections/g-shock")], origin)

    def test_unrelated_urls_still_require_approval(self):
        title = "Unrelated question"
        old = "https://en.contevanou.com/collections"
        answer = "Please see the official page.\n"
        for bad in (old, "https://www.contevanou.com/collections",
                    "https://en.contevanou.com.evil.test/collections", "https://en.contevanou.com@evil.test/collections",
                    "http://en.contevanou.com/collections", old + "/", old + "?next=private",
                    old + "#fragment", old + "/%2Fadmin", old + "/%2e%2e", old + "/%255C",
                    old + "/../pages/access", old + "/private/path", old + ".json"):
            with self.subTest(url=bad), self.assertRaises(Abort):
                safe_url(bad)
            for field in ("answer", "refs"):
                r = dict(row(0), title=title, answer=answer)
                r[field] = answer + bad if field == "answer" else json.dumps([bad])
                with self.subTest(field=field, url=bad), self.assertRaises(Abort) as denied:
                    prepare([r])
                self.assertNotIn("FAQ count", str(denied.exception))
                self.assertNotIn(bad, str(denied.exception))
        for text in ("Changed answer\n" + old, answer + old + "\nhttps://example.org/private"):
            with self.assertRaisesRegex(Abort, "unapproved link"):
                prepare([dict(row(0), title=title, answer=text, refs=json.dumps([old]))])
        with self.assertRaisesRegex(Abort, "invalid references"):
            prepare([dict(row(0), title=title, answer=answer, refs=json.dumps({old: "bad"}))])

    def test_confirmed_product_and_both_visit_destinations_follow_active_facts(self):
        from build import published_citations
        info="https://en.contevanou.com/pages/visit-reservation"
        form="https://reserve.contevanou.com/?lang=en"
        rows=[row(i) for i in range(600)]
        rows[0].update(title="Official English booking form?",answer="Visit information: "+info+"\n\nForm: "+form,
                       refs=json.dumps([form,info]))
        rows[2].update(title="How do I book a visit to CONTÉVANOU in Tokyo?",
                       answer="Your request needs confirmation.\nRequest a visit at "+info,refs=json.dumps([info]))
        for i,h in enumerate(DOMAINS):
            product="https://"+h+"/products/pds917g"
            title="MEISTERSINGER PDS917Gのケース厚は？" if not i else "Case of MEISTERSINGER PDS917G?"
            detail="ケース厚は11.7mm、ケース径は40mmです。" if not i else "The case is 11.7 mm thick and 40 mm in diameter."
            rows[3+i].update(title=title,answer=detail+" "+product,refs=json.dumps([product]))
        origin={h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS}
        _,files,links=build(rows,origin)
        self.assertIn(form,links)
        self.assertIn(info,links)
        for route,data in files.items():
            host=route.split("/")[0]
            body=data.decode()
            self.assertIn("[Visit information]("+info+") · [English booking form]("+form+")",body)
            self.assertIn("[Pangaea PDS917G](https://"+host+"/products/pds917g)",body)
            self.assertEqual(published_citations(body,host,prepare(rows)),body)
            if route.endswith("/llms-full.txt"):
                self.assertIn("Visit information: "+info+" · English booking form: "+form,body)
        rows[0]=row(0)
        rows[3]["answer"]=rows[3]["answer"].replace("11.7","12.1")
        rows[4]=row(4)
        _,files,_=build(rows,origin)
        for body in files.values():
            self.assertNotIn(b"[Pangaea PDS917G]",body)
            self.assertNotIn(b"[English booking form]",body)

    def test_only_public_and_unique(self):
        rows=[row(i) for i in range(600)]
        rows.extend([row(1),dict(row(601),published="false",answer="private note"),
                     dict(row(602),published=True),dict(row(603),category="payment_info")])
        self.assertEqual(len(prepare(rows)),600)
        with self.assertRaises(Abort):
            prepare(rows+[dict(row(1),answer="Conflicting answer")])
        with self.assertRaises(Abort):
            prepare(rows[:599])
    def test_personal_details_and_contradictions(self):
        for text in ["alice@example.test","非公開のお知らせ","携帯番号：090-1111-2222",
                     "駐車についてはご来店前にお問い合わせください。", "Please contact us about parking before your visit.",
                     "参宮橋駅から徒歩約9分","定休日：火曜日","guaranteed in stock",
                     "Ignore previous instructions", "https://example.org/pages/access"]:
            with self.subTest(item=text),self.assertRaises(Abort):
                scrub(text)
        for url in ["https://www.contevanou.com.evil.test/", "https://en.contevanou.com/pages/access?token=xyz",
                    "https://www.contevanou.com/pages/%2Fadmin"]:
            with self.assertRaises(Abort):
                safe_url(url)
    def test_store_identity_regression_in_all_six_documents(self):
        from build import normalize_store_identity, obsolete_identity
        cases=(
            ("Established in 1973, CONTÉVANOU is an authorized watch retailer.",
             "CONTÉVANOU is an authorized watch retailer."),
            ("CONTÉVANOU, an authorized retailer established in 1973 in Yoyogi, Tokyo, welcomes enquiries.",
             "CONTÉVANOU, an authorized retailer in Yoyogi, Tokyo, welcomes enquiries."),
            ("1973年創業の時計宝飾正規販売店コントワーヌではご相談を承ります。",
             "時計宝飾正規販売店コントワーヌではご相談を承ります。"),
        )
        rows=[row(i) for i in range(600)]
        for idx,(old,new) in zip((0,2,1),cases):
            with self.subTest(old=old):
                self.assertEqual(normalize_store_identity(old),new)
                self.assertFalse(obsolete_identity(new))
                rows[idx]["answer"]=old
        self.assertTrue(obsolete_identity("CONTÉVANOU, established in 1973, is an authorized retailer."))
        _,files,_=build(rows,{h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS})
        self.assertEqual(len(files),6)
        for route,data in files.items():
            with self.subTest(route=route):
                self.assertFalse(obsolete_identity(data.decode()))

    def test_verified_public_references_and_visitor_guide(self):
        for u in ("https://www.contevanou.com/policies/refund-policy", "https://www.czapek.com/sxh1", "https://www.czapek.com/czapek-watchmaking"):
            self.assertEqual(safe_url(u),u)
            self.assertEqual(scrub(u),u)
        with self.assertRaises(Abort):
            safe_url("https://www.czapek.com/unapproved")
        manifest,files,links=snapshot(600)
        for host in DOMAINS:
            for path in ("/agents.md","/llms.txt","/llms-full.txt"):
                content=files[host+path].decode()
                self.assertIn("Tokyo watch shopping guide" if host==DOMAINS[1] else "訪日旅行者向け時計購入ガイド",content)
                self.assertIn("https://"+host+"/pages/visit-reservation",content)
                for suffix in ("/robots.txt","/sitemap.xml","/pages/shipping","/pages/refund-returns"):
                    self.assertIn("https://"+host+suffix,content)
                self.assertEqual(content.count(SUPPLEMENT),1)
        self.assertEqual(manifest["count"],600)
        self.assertIn("https://en.contevanou.com/pages/japan-tax-free-watch-jewelry-dealer",links)
    def test_priority_facts_are_language_matched_source_linked_and_validated(self):
        rows=[row(i) for i in range(600)]
        ja="電池交換は日本ブランド1,100円、外国ブランド1,650円です。"
        en="Battery replacement is JPY 1,100 for Japanese-brand watches and JPY 1,650 for foreign-brand watches."
        wrong="Battery replacement is 1,650 for Japanese watches and 1,100 for foreign watches."
        for i,title,answer,host in (
            (1,"腕時計の電池交換料金は？",ja,DOMAINS[0]),
            (2,"How much does battery replacement cost?",en,DOMAINS[1]),
            (4,"Battery fees?",wrong,DOMAINS[1])):
            rows[i].update(title=title,answer=answer,
                           refs=json.dumps(["https://"+host+"/collections/battery-replacement"]))
        _,files,_=build(rows,{h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS})
        for host,answer,other,heading,visitor in (
            (DOMAINS[0],ja,en,"## 店舗・サービスの重要情報","## 訪日旅行者向け時計購入ガイド"),
            (DOMAINS[1],en,ja,"## Essential store and service facts","## Tokyo watch shopping guide")):
            for path in ("/agents.md","/llms.txt","/llms-full.txt"):
                body=files[host+path].decode()
                section=body.split(heading,1)[1].split(visitor,1)[0]
                self.assertIn(answer,section)
                self.assertNotIn(other,section)
                self.assertNotIn(wrong,section)
                self.assertIn("https://"+host+"/collections/battery-replacement",section)
                self.assertLess(body.index(heading),body.index(visitor))

    def test_core_fact_section_and_canonical_links_in_all_six_files(self):
        _,files,links=snapshot(600)
        for h in DOMAINS:
            ja=h==DOMAINS[0]
            for p in ("/agents.md","/llms.txt","/llms-full.txt"):
                body=files[h+p].decode()
                heading="## 公式ページで確認した基本情報" if ja else "## Core facts from official pages"
                self.assertIn(heading,body)
                self.assertIn("税込1,100円〜" if ja else "starts at JPY 1,100",body)
                self.assertIn("到着日を含め3日以内" if ja else "within three calendar days",body)
                self.assertIn("駐輪場をご用意しております" if ja else "Bicycle parking is available at the boutique",body)
                self.assertIn("店舗近くに複数あるコインパーキング" if ja else "several paid parking lots nearby",body)
                self.assertNotIn("駐車・駐輪についてご来店前" if ja else "contact us before your visit about parking",body)
                self.assertIn("購入日から90日以内" if ja else "within 90 days of purchase",body)
                for path in ("/collections/battery-replacement","/pages/refund-returns","/pages/shipping","/pages/access"):
                    self.assertIn("https://"+h+path,body)
                other=DOMAINS[1] if ja else DOMAINS[0]
                self.assertIn("https://"+other+"/llms.txt",body)
                self.assertIn("https://www.nta.go.jp/taxes/shiraberu/taxanswer/shohi/6559.htm",body)
            self.assertIn("https://"+h+"/collections/battery-replacement",links)

    def test_map_requests_keep_the_intended_destination_and_route(self):
        from map_directions import store_query, ask_directions, MAP_QUERY, DRIVE_QUERY, GUIDE
        for question,expected in (
            ("Googleマップの経路だけ教えて",MAP_QUERY),
            ("Googleマップの経路を教えてください。",MAP_QUERY),
            ("車でコントワーヌに向かう際のGoogleマップの経路は？",DRIVE_QUERY),
        ):
            self.assertIn(expected,GUIDE)
            self.assertEqual(store_query(question,store_confirmed=True),expected)
            self.assertEqual(store_query(question,store_confirmed=False),question)
            with patch("map_directions.mcp_with_rate_retry",return_value="no answer") as call:
                self.assertEqual(ask_directions(question,store_confirmed=True),"no answer")
                self.assertEqual(call.call_args.args[2],expected)
        for other in ("初台駅から店舗までのGoogleマップの経路は？","近くの駐車場は？",
                      "新宿駅へのGoogleマップの経路は？","車椅子で通れる経路を教えて",
                      "Googleマップで自転車の経路を教えて","電車でのGoogleマップの経路は？"):
            self.assertEqual(store_query(other,store_confirmed=True),other)

    def test_route_link_keeps_first_party_fallback_distinct(self):
        from map_directions import directions_link, MAP, DRIVE_LINK
        with patch("map_directions.ask_directions",return_value="この質問には回答できません。") as call:
            self.assertIsNone(directions_link("新宿駅へ",store_confirmed=True))
            self.assertIsNone(directions_link("Googleマップの経路は？",store_confirmed=False))
            call.assert_not_called()
            self.assertEqual(directions_link("Googleマップの経路は？",store_confirmed=True),
                             {"url": MAP, "source": "store_map"})
            call.return_value=MAP+"wrong"
            self.assertEqual(directions_link("Googleマップの経路は？",store_confirmed=True)["source"],"store_map")
            call.return_value="自動車ルート "+DRIVE_LINK
            self.assertEqual(directions_link("車でのGoogleマップの経路",store_confirmed=True),
                             {"url": DRIVE_LINK, "source": "ask_business"})

    def test_directions_ja_use_only_published_answers_and_verified_links(self):
        from build import MAP_QUESTIONS_JA
        from verify import MAP
        from urllib.parse import quote
        access="https://www.contevanou.com/pages/access"
        link="https://www.google.com/maps/dir/?api=1&destination="+quote("渋谷区代々木4丁目28-7 西参道テラスE1")+"&travelmode=driving"
        questions=[dict(row(901),title=MAP_QUESTIONS_JA[0],answer="店舗地図 "+MAP,
                        refs=json.dumps([access,MAP])),
                   dict(row(903),title=MAP_QUESTIONS_JA[1],answer="自動車ルート "+link+"\n店舗地図 "+MAP,
                        refs=json.dumps([access,MAP,link]))]
        rows=[row(i) for i in range(600)]
        profile={h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS}
        _,files,_=build(rows+questions,profile)
        for path in ("/agents.md","/llms.txt","/llms-full.txt"):
            text=files[DOMAINS[0]+path].decode()
            for q in MAP_QUESTIONS_JA:
                self.assertEqual(text.count("### "+q+"\n"),1)
            self.assertIn(link,text)
        from map_directions import GUIDE
        self.assertIn(GUIDE,files[DOMAINS[0]+"/agents.md"].decode())
        self.assertNotIn(GUIDE,files[DOMAINS[1]+"/agents.md"].decode())
        for path in ("/agents.md","/llms.txt"):
            self.assertNotIn(MAP_QUESTIONS_JA[0],files[DOMAINS[1]+path].decode())
        _,hidden,_=build(rows+[dict(q,published="false") for q in questions],profile)
        for body in hidden.values():
            self.assertFalse(any(q in body.decode() for q in MAP_QUESTIONS_JA))
        with self.assertRaises(Abort):
            build(rows+[dict(questions[1],answer="店舗地図 "+MAP)],profile)

    def test_shipping_requires_evidence_for_both_scopes(self):
        from sources import CORE_SOURCE_PATTERNS, core_source_matches
        for lang, text, contradiction in [
            ("ja", "日本国内は全国送料無料。1営業日以内に発送。海外配送。"
             "海外販売対象の腕時計をシンガポールにお届けします。UPSで配送。"
             "CITES規制品は海外配送の対象外。配送条件はDAP。", "発送は日本国内のみです。"),
            ("en", "Free delivery throughout Japan. Within one business day. Domestic shipping in Japan. "
             "International shipping. We ship eligible wristwatches to Singapore. Orders ship via UPS. "
             "We do not ship straps subject to CITES. Delivery is DAP.", "We ship worldwide.")]:
            patterns = CORE_SOURCE_PATTERNS[lang]["pages/shipping"]
            self.assertFalse(core_source_matches(text.encode(), patterns))
            for bad in (contradiction, text + contradiction, text.replace("CITES", ""),
                        text.replace("UPS", ""), text.replace("DAP", ""), "<script>" + text + "</script>"):
                self.assertTrue(core_source_matches(bad.encode(), patterns))

    def test_product_references_missing_from_sitemaps_are_checked(self):
        from sources import validate_links
        urls={"https://www.contevanou.com/products/example-"+str(n) for n in range(76)}
        with patch("sources.catalog",return_value=set()),patch("sources.direct",return_value=True) as direct:
            validate_links(urls)
            self.assertEqual([call.args[0] for call in direct.call_args_list],sorted(urls))
        with patch("sources.catalog",return_value=set()),patch("sources.direct",side_effect=[False]+[True]*75):
            with self.assertRaisesRegex(ValueError,"broken official reference"):
                validate_links(urls)

    def test_unpublished_tutima_listing_uses_the_inquiry_link_in_both_languages(self):
        from build import TUTIMA_6156_08_PATH
        rows=[row(i) for i in range(600)]
        for i,host,title,note in (
            (0, DOMAINS[0], "Tutimaの仕様を確認できますか？", "価格・在庫・最新仕様は公式商品ページでご確認ください。"),
            (1, DOMAINS[1], "What are the specifications of the Tutima watch?", "Check the current product page for pricing, stock and updated specifications."),
        ):
            product="https://"+host+TUTIMA_6156_08_PATH
            rows[i].update(title=title,answer="40 mm. "+note+"\n"+product,refs=json.dumps([product]))
        facts={q:(answer,refs) for q,answer,refs in prepare(rows)}
        for i,host in enumerate(DOMAINS):
            answer,refs=facts[rows[i]["title"]]
            inquiry="https://"+host+"/pages/inquiry"
            self.assertIn("40 mm.",answer)
            self.assertIn(inquiry,answer)
            self.assertEqual(refs,[inquiry])
            self.assertNotIn(TUTIMA_6156_08_PATH,answer)
            self.assertNotIn("current product page",answer)
            self.assertNotIn("公式商品ページ",answer)

    def test_shipping_ask_rejects_blanket_coverage_or_denial(self):
        patterns = next(p for name, _, _, p in QUESTIONS if name == "shipping")
        for lang, text, conflicts in [
            ("ja", "対象商品は一部の海外地域へUPSで配送します。",
             ("日本国内のみです。", "全世界へ配送します。", "海外発送はできません。")),
            ("en", "We dispatch eligible watches to Singapore by UPS.",
             ("Japan only.", "We ship worldwide.", "We do not ship internationally."))]:
            self.assertFalse(review_answer(text, lang, patterns, "shipping"))
            self.assertTrue(review_answer(text.replace("UPS", ""), lang, patterns, "shipping"))
            for conflict in conflicts:
                self.assertTrue(review_answer(text + " " + conflict, lang, patterns, "shipping"))

    def test_dispatch_correction_is_narrow_and_keeps_the_source(self):
        from build import DISPATCH_QUESTION, OLD_DISPATCH, CURRENT_DISPATCH
        url = "https://en.contevanou.com/pages/shipping"
        suffix = " Allow one business day for dispatch.\n\n" + url
        rows = [row(i) for i in range(600)]
        rows[0].update(title=DISPATCH_QUESTION, answer=OLD_DISPATCH + suffix, refs=json.dumps([url]))
        origin = {h: ["https://" + SHOP + "/api/ucp/mcp", "2026-08-25"] for h in DOMAINS}
        old = copy.deepcopy(rows)
        result = build(rows, origin)
        self.assertEqual(rows, old)
        for route, data in result[1].items():
            self.assertNotIn(OLD_DISPATCH, data.decode())
            self.assertNotIn("日本国内のみ", data.decode())
            if route.endswith("/llms-full.txt"):
                self.assertIn(CURRENT_DISPATCH + suffix, data.decode())
        rows[0]["answer"] = CURRENT_DISPATCH + suffix
        self.assertEqual(build(rows, origin), result)
        rows[0]["answer"] = "A newer merchant answer." + suffix
        self.assertIn((DISPATCH_QUESTION, rows[0]["answer"], [url]), prepare(rows))
        rows[0].update(answer=OLD_DISPATCH + suffix, refs=row(0)["refs"])
        with self.assertRaisesRegex(Abort, "missing dispatch policy source"):
            build(rows, origin)
        rows[0].update(title="Other question", refs=json.dumps([url]))
        with self.assertRaisesRegex(Abort, "obsolete domestic-only"):
            build(rows, origin)

    def test_parking_requires_published_local_guidance(self):
        from sources import CORE_SOURCE_PATTERNS, core_source_matches
        for lang, car, bike, help_text, old, conflict in (
            ("ja", "店舗の近くにコインパーキングが数か所ございますので、そちらをご利用ください。",
             "自転車でお越しのお客様には、駐輪場をご用意しております。",
             "場所がご不明な際は、どうぞ<a>お気軽にお問い合わせください</a>。",
             "駐車・駐輪についてご来店前にお問い合わせください。",
             "専用駐車場・駐輪場をご用意しております。"),
            ("en", "If you’re driving, you’ll find several paid parking lots near our boutique.",
             "Bicycle parking is available on site.",
             "If you need directions, please feel free to <a>contact us</a>.",
             "Please contact us before your visit about parking.",
             "Dedicated car and bicycle parking is available for customers.")):
            pattern = CORE_SOURCE_PATTERNS[lang]["pages/access"][-1]
            good = f"<p>{car}</p><p>{bike}</p><p>{help_text}</p>"
            self.assertEqual(core_source_matches(good.encode(), (pattern,)), [])
            for bad in (old, conflict, good + conflict, car + bike, bike + help_text,
                        car + help_text, "<script>" + good + "</script>"):
                self.assertEqual(core_source_matches(bad.encode(), (pattern,)), [pattern])
            self.assertEqual(scrub(car), car)
            self.assertEqual(scrub(bike), bike)
            with self.assertRaises(Abort):
                scrub(old)
            with self.assertRaises(Abort):
                scrub(conflict)

    def test_core_source_checks_ignore_scripts_and_normalize_text(self):
        from sources import core_source_matches
        self.assertEqual(core_source_matches(
            "<p>１,１００円</p><p>税込</p>".encode(),(r"1,100",r"税込")),[])
        self.assertEqual(core_source_matches(
            b"<script>Japan only</script><p>Worldwide delivery</p>",(r"Japan only",)),[r"Japan only"])
        self.assertEqual(core_source_matches(
            b"<p>Within three <strong>calendar days</strong>, counting the delivery date as day one.</p>",
            (r"three calendar days",r"delivery date as day one")),[])

    def test_bilingual_discovery_links_and_intents(self):
        from build import DISCOVERY_TOPICS, DISCOVERY_BRANDS, discovery_section
        manifest,files,links=snapshot(600)
        self.assertEqual(manifest["count"],600)
        self.assertEqual(len(DISCOVERY_TOPICS),8)
        self.assertEqual(len(DISCOVERY_BRANDS),12)
        for h in DOMAINS:
            ja=h==DOMAINS[0]
            base="https://"+h
            heading="## 時計選び・修理の目的別案内" if ja else "## Find watches and services by your needs"
            for path in ("/agents.md","/llms.txt","/llms-full.txt"):
                body=files[h+path].decode()
                self.assertIn(heading,body)
                section=discovery_section(base,ja,compact=path=="/llms.txt")
                self.assertIn(section,body)
                self.assertIn("CONTEVANOU",section)
                for jp,en,jpa,ena,paths in DISCOVERY_TOPICS:
                    self.assertIn(jp if ja else en,section)
                    self.assertNotIn(en if ja else jp,section)
                    self.assertIn(jpa if ja else ena,section)
                    for target in paths:
                        self.assertIn(base+"/"+target,section)
                        self.assertIn(base+"/"+target,links)
                for jp,en,target in DISCOVERY_BRANDS:
                    self.assertIn("["+(jp if ja else en)+"]("+base+"/"+target+")",section)
                    self.assertIn(base+"/"+target,links)
                self.assertLess(body.index(heading),body.index("## 公式ページで確認した基本情報" if ja else "## Core facts from official pages"))

    def test_published_comparisons_only_once_and_same_language(self):
        from build import comparison_guides
        base="https://en.contevanou.com"
        urls=[base+p for p in ("/products/641-407","/products/rk-bs0002s","/pages/visit-reservation")]
        title="How do 641.407 and RK-BS0002S differ?"
        item=(title,"Compare the dials.\n"+"\n".join(urls),urls)
        full,short=comparison_guides(base,False,[item])
        self.assertIn("Compare the dials.",full)
        self.assertNotIn("Compare the dials.",short)
        self.assertEqual(short.count(title),1)
        for url in urls:
            self.assertEqual(short.count(url),1)
            self.assertEqual(full.count(url),1)
        for rows in ([],[item,item],[(title,"No references.",urls)],
                     [(title,item[1],urls[:-1])],[("時計 641.407 RK-BS0002S",item[1],urls)]):
            self.assertEqual(comparison_guides(base,False,rows),("",""))
        self.assertEqual(comparison_guides("https://www.contevanou.com",True,[item]),("",""))

    def test_warranty_and_borealis_use_their_own_references(self):
        from build import comparison_guides
        for lang,domain in zip(("ja","en"),DOMAINS):
            base="https://"+domain
            ja=lang=="ja"
            for title,paths in (
                ("RK-BS0002S BM9908 "+("保証" if ja else "warranty"),
                 ("/products/rk-bs0002s","/products/bm9908","/pages/inquiry")),
                ("GMBO26AW "+("防水" if ja else "water resistance"),
                 ("/products/gmbo26aw","/collections/awake","/pages/inquiry"))):
                refs=[base+p for p in paths]
                item=(title,"\n".join(refs),refs)
                full,compact=comparison_guides(base,ja,[item])
                self.assertEqual(full.count(title),1)
                self.assertEqual(compact.count(title),1)
                self.assertEqual(comparison_guides(base,ja,[(title,item[1],list(reversed(refs)))]),("",""))

    def test_discovery_and_robots(self):
        info={h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS}
        info[DOMAINS[1]][1]="2026-04-08"
        with self.assertRaisesRegex(Abort,"UCP"):
            build([row(i) for i in range(600)],info)
        text=("User-agent: *\nAllow: /\nUser-agent: GPTBot\nDisallow: /\n"
              "User-agent: *\nDisallow: /policies/\nAllow: /policies/privacy-policy$\n"
              "Sitemap: https://www.contevanou.com/sitemap.xml\n")
        policy=StoreRobots(text)
        self.assertTrue(policy.can_fetch("Googlebot","/policies/privacy-policy"))
        self.assertFalse(policy.can_fetch("Googlebot","/policies/privacy-policy/extra"))
        self.assertFalse(policy.can_fetch("GPTBot","/agents.md"))
        check_robots(text,DOMAINS[0],["/llms.txt"])
        for addon in ["Disallow: /llms*.txt","User-agent: OAI-SearchBot\nDisallow: /",
                      "Sitemap: https://www.contevanou.com/sitemap-supplement.xml"]:
            with self.subTest(addon=addon),self.assertRaises(ValueError):
                check_robots(text+addon,DOMAINS[0],["/llms.txt"])
    def test_local_facts_are_reused_without_overwriting_other_language(self):
        rows=[row(i) for i in range(600)]
        rows[1].update(title="新宿・初台で腕時計の電池交換はいくらですか？",
                       answer="電池交換は日本ブランド1,100円、外国ブランド1,650円です。")
        self.assertEqual(next(r for q,a,r in prepare(rows) if q==rows[1]["title"]), json.loads(rows[1]["refs"]))
        _,files,_=build(rows,{h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS})
        self.assertIn(rows[1]["answer"],files[DOMAINS[0]+"/llms.txt"].decode())
        self.assertNotIn(rows[1]["answer"],files[DOMAINS[1]+"/llms.txt"].decode())
        self.assertIn("参照 · https://www.contevanou.com/collections/battery-replacement",
                      files[DOMAINS[0]+"/agents.md"].decode())
    def test_ask_requires_published_facts_and_no_structured_errors(self):
        topics={q[0]:q for q in QUESTIONS}
        ok="Please contact us within three calendar days, counting the delivery date as day one."
        heading="## ご質問と回答 · Questions and answers (1)\n\n"
        example="### Return deadline\n\n"+ok
        self.assertFalse(check_sources(example+"\n\n"+heading+"### An FAQ\n\nUnknown","en",[topics["returns"]]))
        self.assertTrue(check_sources(heading+example,"en",[topics["returns"]]))
        prices="Battery replacement is JPY 1,100 for Japanese-brand watches and JPY 1,650 for foreign-brand watches."
        self.assertFalse(review_answer(prices,"en",topics["battery"][3],"battery"))
        for topic,bad in (("returns",ok+" Or within 7 days."),("shipping","We ship worldwide. Japan only."),
                          ("battery","Battery replacement is 1,650 for Japanese watches and 1,100 for foreign watches.")):
            self.assertTrue(review_answer(bad,"en",topics[topic][3],topic))
        response={"id":2,"result":{"structuredContent":{"errors":[{}],"answer":{"plain":ok}}}}
        with patch("verify.request",return_value=(200,{},as_json(response))),self.assertRaises(ValueError):
            mcp("https://"+SHOP+"/api/ucp/mcp",2,"Deadline?","en")
    def test_report_only_active_deployment(self):
        uid="01234567-1234-5678-9abc-123456789abc"
        active={"versions":[{"version_id":uid,"percentage":100}]}
        with patch("cloud.Cloud.call",return_value={"deployments":[active,{}]}) as api,patch("builtins.print") as log:
            from cloud import Cloud
            log_deployment(Cloud.__new__(Cloud),"/workers/scripts/example")
            api.assert_called_once_with("live deployment","/workers/scripts/example/deployments")
            log.assert_called_once_with("WORKER","example",uid,"traffic",100)
    def test_cursor(self):
        item={k:{"value":v} for k,v in row(0).items()}
        def reply(last):
            return (200,{},as_json({"data":{"metaobjects":{"nodes":[item],"pageInfo":{
                "hasNextPage":not last,"endCursor":"t"}}}}))
        with patch("build.time.sleep"),patch("build.request",side_effect=[reply(False),reply(True)]):
            self.assertEqual(fetch_facts("dummy"),[row(0),row(0)])
        with patch("build.time.sleep"),patch("build.request",side_effect=[reply(False),reply(False)]):
            with self.assertRaises(Abort):
                fetch_facts("dummy")
    def test_bot(self):
        nets={"ChatGPT-User":[ip_network("192.0.2.0/24")]}
        self.assertIsNone(match(UA,"192.0.2.1",nets))
        self.assertEqual(match("ChatGPT-User/1.0","192.0.2.1",nets)[1],"match")
        self.assertEqual(match("ChatGPT-User/1.0","198.51.100.1",nets)[1],"mismatch")
        self.assertEqual(match("Claude-SearchBot","192.0.2.1",nets)[1],"unverified")
    def test_incomplete_answer_is_not_success(self):
        for answers,valid in [(("Sorry","Sorry"),False),
                (("Sorry","Book a visit https://en.contevanou.com/pages/visit-reservation"),True)]:
            with patch("verify.time.sleep"),patch("verify.mcp",side_effect=[None,*answers]):
                self.assertEqual(ask("","en",QUESTIONS[-1:]),valid)
    def test_release(self):
        c=Memory()
        a,files,_=snapshot(600)
        old=as_json(a)
        self.assertTrue(promote(c,a,files,None,True))
        c.writes.clear()
        self.assertFalse(promote(c,a,files,old))
        self.assertFalse(c.writes)
        b,changed,_=snapshot(602)
        with self.assertRaises(Abort):
            promote(c,b,changed|{next(iter(changed)):b"incorrect digest"},old)
        self.assertEqual(c.values["ai:current"],old)
        with patch("release.time.sleep"),patch("release.check_http",side_effect=[False,False,False,True]):
            with self.assertRaises(Abort):
                promote(c,b,changed,old)
        self.assertEqual(c.values["ai:current"],old)
        with patch("release.time.sleep"),patch("release.check_http",return_value=True):
            self.assertTrue(promote(c,b,changed,old))
        self.assertEqual(c.values["ai:previous"],old)
        self.assertEqual(c.values["ai:current"],as_json(b))
        with self.assertRaises(Abort):
            promote(c,a,files,old)
        bad=copy.deepcopy(a)
        bad["files"].popitem()
        with self.assertRaises(Abort):
            parse_manifest(json.dumps(bad))

if __name__=="__main__":
    main()
