import json

def read_text_to_json(file_path):
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            # 先读取文本内容（字符串）
            text_content = f.read()
            # json.loads() 将字符串解析为JSON对象
            json_data = json.loads(text_content)
        print("文本内容解析为JSON成功")
        return json_data
    except json.JSONDecodeError:
        print("文本内容不是合法的JSON格式")
        return None
qj_list = []
data = read_text_to_json(r"D:\\Desktop\\4.txt")
episodes = data.get("episodes", [])
for item in episodes:
    qj_list.append(item.get("bvid"))
print(len(qj_list))