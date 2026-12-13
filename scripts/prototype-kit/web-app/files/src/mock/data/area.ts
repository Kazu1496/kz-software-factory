/**
 * api/customer/area/ の area の代わり。トップ・エリアの日本地図（Japan.tsx の JAPAN_MAP）が
 * 7 つのエリア名をすべて引くので、どれかが欠けると SSR が落ちる。都道府県は各エリア 1〜2 件だけ。
 */
const pref = (id: number, name: string, path: string, areaName: string, existsSampleApp = true) => ({
  id,
  prefecture_name: name,
  prefecture_name_path: path,
  area_name: areaName,
  exists_sample_app: existsSampleApp,
});

export const areaData = [
  { area_name: "北海道・東北", prefectures: [pref(1, "北海道", "hokkaido", "北海道・東北"), pref(4, "宮城県", "miyagi", "北海道・東北")] },
  { area_name: "関東", prefectures: [pref(13, "東京都", "tokyo", "関東"), pref(14, "神奈川県", "kanagawa", "関東")] },
  { area_name: "北陸・甲信越", prefectures: [pref(15, "新潟県", "niigata", "北陸・甲信越", false)] },
  { area_name: "東海", prefectures: [pref(23, "愛知県", "aichi", "東海")] },
  { area_name: "近畿", prefectures: [pref(27, "大阪府", "osaka", "近畿")] },
  { area_name: "中国・四国", prefectures: [pref(34, "広島県", "hiroshima", "中国・四国")] },
  { area_name: "九州・沖縄", prefectures: [pref(40, "福岡県", "fukuoka", "九州・沖縄")] },
];
