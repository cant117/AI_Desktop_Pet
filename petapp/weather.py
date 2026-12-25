"""今日天氣（Open-Meteo，免費且不需要金鑰）。"""

import requests

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# 地名服務對台灣簡稱支援很差（「高雄」會查到四川），所以直接內建座標
TAIWAN = {
    "基隆": (25.13, 121.74), "台北": (25.04, 121.56), "新北": (25.01, 121.46),
    "桃園": (24.99, 121.30), "新竹": (24.80, 120.97), "苗栗": (24.56, 120.82),
    "台中": (24.15, 120.67), "彰化": (24.08, 120.54), "南投": (23.91, 120.68),
    "雲林": (23.71, 120.54), "嘉義": (23.48, 120.45), "台南": (22.99, 120.21),
    "高雄": (22.63, 120.30), "屏東": (22.67, 120.49), "宜蘭": (24.75, 121.75),
    "花蓮": (23.98, 121.60), "台東": (22.76, 121.14), "澎湖": (23.57, 119.58),
    "金門": (24.43, 118.32), "馬祖": (26.16, 119.95), "連江": (26.16, 119.95),
}

CODES = {
    0: "晴朗", 1: "大致晴朗", 2: "多雲時晴", 3: "陰天", 45: "有霧", 48: "有霧",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "凍雨", 57: "凍雨",
    61: "小雨", 63: "下雨", 65: "大雨", 66: "凍雨", 67: "凍雨",
    71: "小雪", 73: "下雪", 75: "大雪", 77: "雪粒",
    80: "陣雨", 81: "陣雨", 82: "強陣雨", 85: "陣雪", 86: "陣雪",
    95: "雷雨", 96: "雷雨夾冰雹", 99: "雷雨夾冰雹",
}


class WeatherError(Exception):
  pass


def _get(url: str, params: dict) -> dict:
  try:
    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    return response.json()
  except (requests.RequestException, ValueError) as e:
    raise WeatherError("天氣服務暫時連不上") from e


def locate(city: str):
  """回傳 (顯示名稱, 緯度, 經度)。"""
  city = city.strip()
  short = city.replace("臺", "台")
  if short[-1:] in ("市", "縣"):
    short = short[:-1]
  if short in TAIWAN:
    return (f"台灣{short}", *TAIWAN[short])
  results = _get(GEOCODE_URL, {"name": city, "count": 10, "language": "zh"}).get("results")
  if not results:
    raise WeatherError(f"找不到「{city}」，可以試試英文地名")
  best = max(results, key=lambda r: r.get("population") or 0)
  names = dict.fromkeys(filter(None, (best.get("country"), best.get("admin1"), best["name"])))
  return " ".join(names), best["latitude"], best["longitude"]


def fetch_weather(city: str) -> str:
  place, latitude, longitude = locate(city)
  data = _get(FORECAST_URL, {
      "latitude": latitude,
      "longitude": longitude,
      "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
      "timezone": "auto",
      "forecast_days": 1,
  })
  try:
    day = {key: values[0] for key, values in data["daily"].items()}
    text = (
        f"{place}：{CODES.get(day['weather_code'], '天氣多變')}，"
        f"{day['temperature_2m_min']:.0f}~{day['temperature_2m_max']:.0f}°C"
    )
  except (KeyError, IndexError, TypeError) as e:
    raise WeatherError("天氣服務回傳了看不懂的內容") from e
  rain = day.get("precipitation_probability_max")
  return text + (f"，降雨機率 {rain:.0f}%" if rain is not None else "")
