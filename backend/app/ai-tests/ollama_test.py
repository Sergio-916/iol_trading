from ollama import Client
from test_stocks import get_stock_price

# Явно указываем адрес Docker-контейнера
client = Client(host='http://localhost:11434')
model_name = 'qwen2.5:32b'

# Описываем инструменты
tools = [
    {
        'type': 'function',
        'function': {
            'name': 'get_stock_price',
            'description': 'Получить текущую стоимость акций по тикеру',
            'parameters': {
                'type': 'object',
                'properties': {
                    'ticker': {
                        'type': 'string',
                        'description': 'Тикер компании (например, AAPL)',
                    },
                },
                'required': ['ticker'],
            },
        },
    },
] 
messages = [
    {'role': 'system', 'content': 'Ты финансовый ассистент. Вызывай get_stock_price только для акций. На общие вопросы отвечай текстом.'},
    {'role': 'user', 'content': 'What is the price of Apple stock?'}
]

response = client.chat(
    model=model_name,
    messages=messages,
    tools=tools,
)
# 2. Проверка: модель хочет вызвать инструмент или просто поговорить?
if not response.message.tool_calls:
    # Модель просто ответила текстом
    print(f"AI: {response.message.content}")
else:
    # Модель хочет вызвать инструменты
    messages.append(response.message)
    
    for call in response.message.tool_calls:
        if call.function.name == 'get_stock_price':
            ticker = call.function.arguments.get('ticker')
            print(f"--- Вызываю инструмент для: {ticker} ---")
            
            result = get_stock_price(ticker=ticker)
            
            messages.append({
                'role': 'tool',
                'content': str(result),
            })
    
    # Получаем финальный ответ от модели на основе данных из инструмента
    final_response = client.chat(model=model_name, messages=messages)
    print(f"AI: {final_response.message.content}")