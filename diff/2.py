import json

# script\utils\parse\space\space.py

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

hj_list = []

data1 = read_text_to_json(r"D:\\Desktop\\1.txt")
episodes1 = data1.get("archives", {})
for collection_name, collection_data in episodes1.items():
    episodes2 = collection_data.get("episodes", [])
    for episode3 in episodes2:
        hj_list.append(episode3.get("bvid"))

qj_list = []
# 示例调用
data = read_text_to_json(r"D:\\Desktop\\3.txt")
episodes = data.get("episodes", [])
for item in episodes:
    qj_list.append(item.get("bvid"))

diff_a = set(qj_list) - set(hj_list)

info_json = {
    "episodes": []
}

vlist = []
for item in episodes:
    if item.get("bvid") in diff_a:
        vlist.append(item)

info_json["episodes"].extend(vlist)

with open("D:\Desktop\\4.txt", 'w', encoding='utf-8') as f:
    # 写入字符串（注意：write只接受字符串，非字符串需先转换）
    json.dump(info_json, f, ensure_ascii=False, indent=4)