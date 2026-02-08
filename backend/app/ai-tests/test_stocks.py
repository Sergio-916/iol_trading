def get_stock_price(ticker: str):
    # Здесь могла бы быть логика запроса к API биржи
    prices = {"AAPL": 180, "TSLA": 250, "BTC": 65000}
    price = prices.get(ticker.upper(), "неизвестно")
    return f"Цена {ticker}: {price}"