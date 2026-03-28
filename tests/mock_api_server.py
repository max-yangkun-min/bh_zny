"""用于测试 OpenAPI Tool Registry 的 mock FastAPI 服务"""

from fastapi import FastAPI, Query
from pydantic import BaseModel

app = FastAPI(title="Mock Weather API", description="天气查询和城市管理的示例 API", version="1.0.0")


class WeatherResponse(BaseModel):
    city: str
    temperature: float
    humidity: int
    description: str


class CityInfo(BaseModel):
    name: str
    country: str
    population: int


class CreateCityRequest(BaseModel):
    name: str
    country: str
    population: int = 0


CITIES = {
    "beijing": CityInfo(name="Beijing", country="CN", population=21540000),
    "tokyo": CityInfo(name="Tokyo", country="JP", population=13960000),
    "london": CityInfo(name="London", country="GB", population=8982000),
}


@app.get("/weather", operation_id="getWeather", summary="查询城市天气")
async def get_weather(
    city: str = Query(..., description="城市名称"),
    units: str = Query("celsius", description="温度单位", enum=["celsius", "fahrenheit"]),
) -> WeatherResponse:
    temp = 22.5 if units == "celsius" else 72.5
    return WeatherResponse(city=city, temperature=temp, humidity=65, description="晴")


@app.get("/cities", operation_id="listCities", summary="列出所有城市")
async def list_cities() -> list[CityInfo]:
    return list(CITIES.values())


@app.get("/cities/{city_id}", operation_id="getCity", summary="查询城市详情")
async def get_city(city_id: str) -> CityInfo:
    return CITIES.get(city_id, CityInfo(name=city_id, country="Unknown", population=0))


@app.post("/cities", operation_id="createCity", summary="创建城市")
async def create_city(body: CreateCityRequest) -> CityInfo:
    city = CityInfo(name=body.name, country=body.country, population=body.population)
    CITIES[body.name.lower()] = city
    return city


@app.delete("/cities/{city_id}", operation_id="deleteCity", summary="删除城市")
async def delete_city(city_id: str) -> dict:
    CITIES.pop(city_id, None)
    return {"deleted": city_id}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=9100)
