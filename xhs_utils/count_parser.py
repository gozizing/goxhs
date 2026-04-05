import re


class CountParser:
    """处理计数字段的工具类"""

    @staticmethod
    def to_safe_int(value) -> int:
        """
        将输入转换为安全的整数。
        支持：None, 字符串数字, 带单位字符串 (如 '1.6万', '2k')
        """
        # 1. 处理空值
        if value is None or str(value).strip() == "":
            return 0

        # 转为字符串并统一去空格
        input_str = str(value).strip().replace(",", "")

        try:
            # 2. 如果本身就是纯数字或浮点数字符串，先尝试直接转换
            return int(float(input_str))
        except ValueError:
            # 3. 处理带单位的情况
            return CountParser._handle_units(input_str)

    @staticmethod
    def _handle_units(text: str) -> int:
        # 定义单位映射逻辑
        units = {
            '万': 10000,
            'w': 10000,
            'k': 1000,
            '千': 1000,
            '亿': 100000000
        }

        # 使用正则提取数字部分和单位部分
        # 匹配整数或小数：^(\d+\.?\d*)
        match = re.match(r"^(\d+\.?\d*)([万wk千亿]?)", text)

        if not match:
            return 0

        num_part = match.group(1)
        unit_part = match.group(2)

        try:
            num = float(num_part)
            multiplier = units.get(unit_part, 1)
            return int(num * multiplier)
        except (ValueError, TypeError):
            return 0
