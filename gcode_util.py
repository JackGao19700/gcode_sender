#! .venv\scripts\python.exe
"""
G-code发送器 - 支持GRBL协议的串口发送程序
增加伪指令支持：;%开头的指令
"""

import ast
from typing import Optional, Dict, Any, List, Tuple,Union,Callable

DEBUG = False
SEPERATOR_NUM = 80
PREFIX_LEVEL1 = " " * 3
PREFIX_LEVEL2 = " " * 16

PSEUDO_PREFIX_CHAR='@'
class PseudoInstructionError(Exception):
    """伪指令错误"""
    pass

class DynamicString:
    unique_var_idx:int=0
    def __init__(self,string_with_variables:str):
        #self.f_string: str               # 模板f字符串
        #self.param_dict: Dict[str, str]  # 模板f字符串中的变量及其表达式
        self.f_string, self.param_dict = self._parse_dynamic_string(string_with_variables)

    def _get_gcodestr_unique_var_name(self):
        DynamicString.unique_var_idx += 1
        return "_gcode_var"+str(DynamicString.unique_var_idx)

    def _parse_dynamic_string(self, string_with_variables: str)->Tuple[str,Dict[str,str]]:
        """
        解析带变量的字符串，返回f字符串计对呀f字符串中变量和表达式的mapping.
        格式：
        - 简单变量引用: @量名  (如 G1 X@count)， @为PSEUDO_PREFIX_CHAR定义
        - 复杂表达式: @(表达式) (如 G1 X@(i*2+3*j+50))， @为PSEUDO_PREFIX_CHAR定义
        Args:
            string_with_variables: 带有变量引用的字符串
        Returns:
            str:f_string字符串模板
            Dict[str,str]]: f_string中的变量 到 变量的表达式的dict.
        """
        varname_expression_pair = {}
        if not (PSEUDO_PREFIX_CHAR in string_with_variables):
            f_string = string_with_variables
            var_expression_mapping = {}
            return f_string, var_expression_mapping

        tokens = []
        i = 0
        length = len(string_with_variables)
        last_pos = 0

        while i < length:
            if string_with_variables[i] == PSEUDO_PREFIX_CHAR:
                # 添加%之前的文本
                if i > last_pos:
                    tokens.append(string_with_variables[last_pos:i])

                i += 1
                if i < length and string_with_variables[i] == '(':
                    # 复杂表达式: @(...), @为PSEUDO_PREFIX_CHAR定义
                    i += 1  # 跳过 '('
                    start = i
                    bracket_count = 1

                    # 查找匹配的右括号
                    while i < length and bracket_count > 0:
                        if string_with_variables[i] == '(':
                            bracket_count += 1
                        elif string_with_variables[i] == ')':
                            bracket_count -= 1
                        i += 1

                    if bracket_count == 0:
                        # 提取括号内的表达式
                        expr = string_with_variables[start:i - 1].strip()
                        unique_gcode_varname = self._get_gcodestr_unique_var_name()
                        varname_expression_pair[unique_gcode_varname] = expr
                        tokens.append("{" + unique_gcode_varname + "} ")
                        last_pos = i
                    else:
                        # 括号不匹配
                        raise PseudoInstructionError(f"‘{string_with_variables}’(与)不匹配.")
                else:
                    # 简单变量: %变量名
                    start = i
                    # 变量名由字母、数字、下划线组成
                    while i < length and (string_with_variables[i].isalnum() or string_with_variables[i] == '_'):
                        i += 1

                    if i > start:
                        var_name = string_with_variables[start:i]
                        varname_expression_pair[var_name] = var_name
                        tokens.append("{" + var_name + "} ")
                        last_pos = i
                    else:
                        # 单独的PSEUDO_PREFIX_CHAR字符，格式错误
                        raise PseudoInstructionError(f"‘{string_with_variables}中{PSEUDO_PREFIX_CHAR}必须使用在表达式或变量前.")
            else:
                i += 1

        # 添加剩余的文本
        if last_pos < length:
            tokens.append(string_with_variables[last_pos:])

        f_string = "".join(tokens)
        return f_string, varname_expression_pair
    def eval(self,evaluate:Callable):
        var_value_pair = {}

        for var, express in self.param_dict.items():
            var_value_pair[var] = evaluate(express)
            if not (type(var_value_pair[var]) in (int, float)):
                raise PseudoInstructionError(f"'{express}'不是数值.")
        real_string = self.f_string.format(**var_value_pair)
        return real_string

class LogicalExpressionValidator(ast.NodeVisitor):
    """
    遍历抽象语法树，验证是否为纯逻辑表达式（结果为布尔值）
    兼容Python 3.6+，支持比较运算内包含数值运算（如a+15、b*2）
    """

    def __init__(self):
        self.has_boolean_op = False  # 是否包含比较/逻辑运算（核心标记）
        self.invalid_ops = []  # 记录非法运算节点

    def visit_Compare(self, node):
        """标记：包含比较运算（==/>/<等）"""
        self.has_boolean_op = True
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        """标记：包含逻辑运算（and/or）"""
        self.has_boolean_op = True
        self.generic_visit(node)

    def visit_UnaryOp(self, node):
        """标记：包含not运算（合法），其他一元运算（如-a）非法"""
        if isinstance(node.op, ast.Not):
            self.has_boolean_op = True
            self.generic_visit(node)
        else:
            self.invalid_ops.append(f"UnaryOp({type(node.op).__name__})")

    def visit_BinOp(self, node):
        """
        二元运算（+/-/*等）规则：
        1. 若父节点是Compare（如count==a+15）→ 合法，仅递归检查子节点
        2. 若脱离Compare（如a+15）→ 非法
        """
        # 递归检查子节点（先确保子节点无非法内容）
        self.generic_visit(node)

        # 检查当前BinOp是否在Compare内（通过向上遍历父节点）
        parent = getattr(node, 'parent', None)
        in_compare = False
        while parent:
            if isinstance(parent, ast.Compare):
                in_compare = True
                break
            parent = getattr(parent, 'parent', None)

        # 若不在Compare内，且整体无布尔运算 → 标记为非法
        if not in_compare and not self.has_boolean_op:
            self.invalid_ops.append(f"BinOp({type(node.op).__name__})")

    def visit_Call(self, node):
        """函数调用（如len()、print()）→ 非法"""
        self.invalid_ops.append(f"Call({node.func.id if hasattr(node.func, 'id') else 'unknown'})")
        self.generic_visit(node)

    def visit_Assign(self, node):
        """赋值语句（如a=3）→ 非法"""
        self.invalid_ops.append("Assign")
        self.generic_visit(node)

    def generic_visit(self, node):
        """遍历所有节点，为每个节点添加parent属性（方便向上溯源）"""
        for child in ast.iter_child_nodes(node):
            child.parent = node  # 给子节点添加父节点引用
            self.visit(child)


def is_valid_boolean_expression(expr_str: str) -> bool:
    """
    精准判断字符串是否为“结果为布尔值的逻辑表达式”
    :param expr_str: 待检查的字符串
    :return: 是逻辑表达式返回True，否则返回False
    """
    # 步骤1：语法合法性检查
    try:
        tree = ast.parse(expr_str, mode='eval')
    except SyntaxError as e:
        print(f"语法错误：{e}")
        return False

    # 步骤2：初始化验证器并遍历语法树
    validator = LogicalExpressionValidator()
    # 给根节点添加parent属性（None）
    tree.parent = None
    validator.visit(tree)

    # 步骤3：最终判定规则
    # 规则1：必须包含核心布尔运算（比较/逻辑/not）
    # 规则2：不能有任何非法运算
    is_valid = validator.has_boolean_op and len(validator.invalid_ops) == 0

    # 调试用（可选）：打印判定过程
    # print(f"表达式：{expr_str} | 有布尔运算：{validator.has_boolean_op} | 非法运算：{validator.invalid_ops}")

    return is_valid
