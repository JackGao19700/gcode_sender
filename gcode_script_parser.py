#! .venv\scripts\python.exe
"""
G-code发送器 - 支持GRBL协议的串口发送程序
增加伪指令支持：;%开头的指令
"""

import re
import ast

from typing import Optional, Dict, Any, List, Tuple,Union,Callable
from enum import IntEnum,Enum
from dataclasses import dataclass

from gcode_util import DynamicString,PseudoInstructionError
from gcode_util import PREFIX_LEVEL1,PSEUDO_PREFIX_CHAR

class LineType(Enum):
    """行类型"""
    GCODE = "gcode"  # 普通G代码
    COMMENT_OR_EMPTY = "comment"  # 普通注释或空行
    UNSUPPORT_PSEUDO = "unsupport_pseudo"

    # 伪指令类型
    PSEUDO_VAR = "pseudo_var"       # %var
    PSEUDO_FOR = "pseudo_for"       # %for
    PSEUDO_NEXT = "pseudo_next"     # %next
    PSEUDO_FUNCTION = "pseudo_function"  # %functionname(para1,para2...)
    PSEUDO_IF = "pseudo_if"         # %if
    PSEUDO_GOTO = "pseudo_goto"     # %goto
    PSEUDO_LABEL = "pseudo_label"   # %label

@dataclass
class ProcessedLine:
    """预处理后的行信息"""
    line_type: LineType
    line_num: int                                       # 原始行号（0基）
    original_content: str                               # 原始内容
    processed_content: Union[str, dict,DynamicString]   # 处理后的内容

class PseudoInstructionProcessor:
    """伪指令处理器 - 支持@开头的指令,其中@为PSEUDO_PREFIX_CHAR定义"""
    def __init__(self,funs_implementation=None,verbose=False):
        self.verbose = verbose

        self.labels: Dict[str, int] = {}                # 标签 -> 原始行号
        self.for_next_map: Dict[int, int] = {}          # for的ip -> next的ip
        self.processed_lines: List[ProcessedLine] = []  # 预处理后的行

        self.funs_implementation=funs_implementation
    def _reset(self):
        self.labels = {}                # 标签 -> 原始行号
        self.for_next_map = {}          # for的ip -> next的ip
        self.processed_lines = []       # 预处理后的行

    def _pre_process(self,lines: List[str]):
        self.__get_label_line_mapping(lines)

    def _post_process(self):
        for_stack = []  # 临时栈，存储for的位置
        for pline in self.processed_lines:
            if pline.line_type == LineType.PSEUDO_FOR:
                for_stack.append(pline.line_num)
            elif pline.line_type == LineType.PSEUDO_NEXT:
                if not for_stack:
                    raise PseudoInstructionError(f"行#{pline.line_num}:next {pline.processed_content['var']}没有对应的for")
                for_position = for_stack.pop()
                if self.processed_lines[for_position].processed_content["var"] != pline.processed_content["var"]:
                    raise PseudoInstructionError(f"行#{pline.line_num}:next {pline.processed_content['var']}没有对应的for")

                self.for_next_map[for_position] = pline.line_num
                if self.verbose:
                    print(f"{PREFIX_LEVEL1}建立for-next映射: for行{for_position} <-> next行{pline.line_num}")

        if for_stack:
            no_next_for_lines=[str(line) for line in for_stack]
            raise PseudoInstructionError(f"存在{len(for_stack)}行未闭合的for循环,位置: {','.join(no_next_for_lines)}")
    def process(self, lines: List[str]) -> List[ProcessedLine]:
        """
        预处理所有行
        两步合一：
        1. 第一遍扫描：收集所有标签名及其行号
        2. 第二遍处理：解析每一行，生成ProcessedLine对象，并建立for-next对应关系
        Args:
            lines: 原始文件的所有行
        Returns:
            预处理后的行对象列表
        """
        self._reset()

        # 第一步：预处理. 如扫描所有行，收集标签，等等.
        self._pre_process(lines)

        # 第二步：处理每一行，生成ProcessedLine
        for line_num, raw_line in enumerate(lines):
            line = raw_line.split(';', 1)[0].strip()  # remove comment start with ';'

            # 空行
            if not line:
                self.processed_lines.append(ProcessedLine(
                    line_type=LineType.COMMENT_OR_EMPTY,
                    line_num=line_num,
                    original_content=raw_line.strip(),
                    processed_content=""
                ))
                continue

            # 检查是否是伪指令行（整行以%开头）
            if line.startswith(PSEUDO_PREFIX_CHAR):
                pseudo_content = line[1:].strip()
                processed = self._parse_pseudo_instruction(line_num, raw_line, pseudo_content)
                self.processed_lines.append(processed)
                continue

            # 普通G代码行
            processed = self._parse_gcode_expressions(line_num,raw_line.strip())
            self.processed_lines.append(processed)

        # 第三步：后处理。如建立for-next对应关系,检查for/next是否匹配
        self._post_process()

        return self.processed_lines

    def __get_label_line_mapping(self,lines: List[str]):
        for line_num, raw_line in enumerate(lines):
            line = raw_line.split(';',1)[0].strip()     #remove comment start with ';'
            if line.startswith(PSEUDO_PREFIX_CHAR):
                tokens = line[1:].split()
                if not tokens or not line[1].strip():  # %必须是伪指令，后面不能是空格，也不能什么也没有
                    raise PseudoInstructionError(f"Line#{line_num}:‘{raw_line.rstrip()}’语法错误。")

                if tokens[0]== 'label':
                    if len(tokens)!=2:
                        raise PseudoInstructionError(f"Line#{line_num}:‘{raw_line.rstrip()}’语法错误。")

                    self.labels[tokens[1]] = line_num
                    if self.verbose:
                        print(f"{PREFIX_LEVEL1}记录标签 '{tokens[1]}' 在行 {line_num + 1}")
    def _parse_gcode_expressions(self,line_num: int,gcode_line: str) -> ProcessedLine:
        """
        解析G代码行中的表达式，返回令牌列表
        格式：
        - 简单变量引用: @变量名  (如 G1 X@count)，@为PSEUDO_PREFIX_CHAR定义
        - 复杂表达式: @(表达式) (如 G1 X@(i*2+3*j+50))，@为PSEUDO_PREFIX_CHAR定义
        Args:
            raw_line: 原始G代码行
        Returns:
            ProcessedLine对象
        """
        try:
            dynamic_string:DynamicString=DynamicString(gcode_line)
            return ProcessedLine(
                line_type=LineType.GCODE,
                line_num=line_num,
                original_content=gcode_line,
                processed_content=dynamic_string
            )
        except PseudoInstructionError as e:
            raise PseudoInstructionError(f"Line#{line_num}:{e}")
    def _parse_pseudo_instruction(self, line_num: int, original_line: str, pseudo_content: str) -> ProcessedLine:
        """
        解析伪指令，返回ProcessedLine对象
        Args:
            line_num: 原始行号
            original_line: 原始行内容
            pseudo_content: 去掉 '@' 后的内容, @为PSEUDO_PREFIX_CHAR定义.
        Returns:
            ProcessedLine对象
        """
        original_line = original_line.strip()
        tokens=pseudo_content.split()
        #我们已经在_pre_process中检查语法，保证%后一定至少有一个非空字符
        assert len(tokens) >=1, "Impossible Error"

        if tokens[0] == 'label':
            if len(tokens)!=2:
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’语法错误。")

            return ProcessedLine(
                line_type=LineType.PSEUDO_LABEL,
                line_num=line_num,
                original_content=original_line,
                processed_content=""
            )

        # 处理var指令
        if tokens[0] == 'var':
            if len(tokens)==1:
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’语法错误。")

            var_def = pseudo_content[len('var'):].strip()
            try:
                name, expr = self._parse_var_definition(var_def)
                return ProcessedLine(
                    line_type=LineType.PSEUDO_VAR,
                    line_num=line_num,
                    original_content=original_line,
                    processed_content={'name': name, 'expr': expr}
                )
            except PseudoInstructionError as e:
                print(f"{PREFIX_LEVEL1}变量定义错误: {e}")
                raise  e

        # 处理for指令
        if tokens[0] == 'for':
            if len(tokens)==1:
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’语法错误。")

            for_expr = pseudo_content[len('for'):].strip()
            try:
                var_name, iter_expr = self._parse_for_expression(for_expr)
                return ProcessedLine(
                    line_type=LineType.PSEUDO_FOR,
                    line_num=line_num,
                    original_content=original_line,
                    processed_content={'var': var_name, 'iter': iter_expr}
                )
            except PseudoInstructionError as e:
                print(f"{PREFIX_LEVEL1}for循环错误: {e}")
                raise e

        # 处理next指令
        if tokens[0] == 'next':
            if len(tokens)==1:
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’语法错误。")

            var_name = pseudo_content[len('next'):].strip()
            if var_name=="":
                print(f"{PREFIX_LEVEL1}行#{line_num}:next语法错误")
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’next格式错误，需要'next var_name'")

            return ProcessedLine(
                line_type=LineType.PSEUDO_NEXT,
                line_num=line_num,
                original_content=original_line,
                processed_content={'var': var_name}
            )

        # 处理函数调用 (格式: functionname(para1, para2, ...))
        # 匹配模式: 单词后面跟括号，括号内可以有参数
        function_match = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*)\)$', pseudo_content.strip())
        if function_match:
            func_name = function_match.group(1)
            params_str = function_match.group(2).strip()

            # 解析参数
            # TODO List:需要分析函数参数，如果其中有@token[@为PSEUDO_PREFIX_CHAR定义]表示是变量，需要记录下来，调用是eval值才能使用
            params:List[DynamicString] = []
            if params_str:
                # 简单的参数分割，按逗号分隔
                raw_params = [p.strip() for p in params_str.split(',')]
                for p in raw_params:
                    if p:  # 忽略空参数
                        dynamic_string:DynamicString = DynamicString(p)
                        params.append(dynamic_string)
            return ProcessedLine(
                line_type=LineType.PSEUDO_FUNCTION,
                line_num=line_num,
                original_content=original_line,
                processed_content={'name': func_name, 'params': params}
            )

        # 处理goto指令
        if tokens[0] == 'goto':
            if len(tokens)!=2:
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中goto语法错误。")

            # 获取goto后面的目标. 如果目标是标签名，替换为行号.
            if not tokens[-1].isdigit():
                target_line = self.labels.get(tokens[-1])  # 原始行号
                if target_line is None:
                    raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中{tokens[-1]}未定义.")

                tokens[-1] = str(target_line)

                # 纯goto指令
                return ProcessedLine(
                    line_type=LineType.PSEUDO_GOTO,
                    line_num=line_num,
                    original_content=original_line,
                    processed_content={'target': tokens[-1]}
                )

        # 处理if指令
        if tokens[0] == 'if':
            return self._parse_if_instruction(line_num, original_line, pseudo_content)

        # 未知伪指令，当作注释处理
        if self.verbose:
            print(f"{PREFIX_LEVEL1}未知伪指令，忽略: {pseudo_content}")
        return ProcessedLine(
            line_type=LineType.UNSUPPORT_PSEUDO,
            line_num=line_num,
            original_content=original_line,
            processed_content=""
        )

    def _parse_if_instruction(self, line_num: int, original_line: str, pseudo_content: str) -> ProcessedLine:
        """
           解析if指令，有三种格式:
           1. %if condition goto label          # 条件跳转
           2. %if condition assignment          # 条件赋值 (如 varname=2 或 varname=3*4+i)
           3. %if condition gcode               # 条件G代码 (如 m114 %varname 或 g%num x%x_cord y%y_cord)
        """
        words = pseudo_content.split()
        if len(words) <= 2:
            raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’语法错误")

        # 找到condition的结束位置
        # condition可能包含空格和运算符，所以需要智能分割

        # 情况1: 检查是否有goto
        if words[-2]=='goto':
            condition = ' '.join(words[1:-2])
            target = words[-1]

            # 如果目标是标签名，替换为行号
            if not target.isdigit():
                target_line = self.labels.get(target)
                if target_line is None:
                    raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中标签{target}未定义.")
                target = str(target_line)

            if not self._is_valid_boolean_expression(condition):
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中'{condition}'不是有效的逻辑表达式.")

            return ProcessedLine(
                line_type=LineType.PSEUDO_IF,
                line_num=line_num,
                original_content=original_line,
                processed_content={
                    'type': 'goto',
                    'condition': condition,
                    'target': target
                }
            )

        # 情况2和3: 没有goto,需要解析出完整的condition表达式
        # 从后往前找，找到第一个能成功解析为Python表达式的就是condition
        full_text = pseudo_content[len('if'):].strip()
        tokens = full_text.split()
        condition = None
        action = None

        # 从最后一个token开始，逐步向前增加
        for i in range(len(tokens), 0, -1):
            candidate_condition = ' '.join(tokens[:i])
            candidate_action = ' '.join(tokens[i:]) if i < len(tokens) else ""

            try:
                # 尝试解析condition部分
                ast.parse(candidate_condition, mode='eval')
                # 解析成功，找到了condition
                condition = candidate_condition
                action = candidate_action
                break
            except SyntaxError:
                # 解析失败，继续向前尝试
                continue

        if condition is None:
            raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中条件表达式语法错误。")

        if not action:
            raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’缺少操作（赋值或G代码）。")

        # 判断action是赋值还是G代码
        if '=' in action and action.split('=')[0].strip().isidentifier():
            # 赋值语句
            name, expr = action.split('=', 1)
            name = name.strip()
            expr = expr.strip()

            if not name.isidentifier():
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中变量名'{name}'无效。")

            try:
                # 尝试解析condition部分
                ast.parse(expr, mode='eval')
            except SyntaxError:
                raise PseudoInstructionError(f"Line#{line_num}:‘{original_line}’中变量赋值表达式'{expr}'无效。")

            return ProcessedLine(
                line_type=LineType.PSEUDO_IF,
                line_num=line_num,
                original_content=original_line,
                processed_content={
                    'type': 'assignment',
                    'condition': condition,
                    'var_name': name,
                    'expr': expr
                }
            )
        else:
            # G代码，可以引用参数
            dynamic_string:DynamicString = DynamicString(action)
            return ProcessedLine(
                line_type=LineType.PSEUDO_IF,
                line_num=line_num,
                original_content=original_line,
                processed_content={
                    'type': 'gcode',
                    'condition': condition,
                    'gcode': dynamic_string
                }
            )

    def _parse_var_definition(self, var_def: str) -> Tuple[str, str]:
        """解析变量定义"""
        if '=' not in var_def:
            raise PseudoInstructionError(f"变量定义格式错误，需要'=': {var_def}")

        name, expr = var_def.split('=', 1)
        return name.strip(), expr.strip()

    def _parse_for_expression(self, for_expr: str) -> Tuple[str, str]:
        """
        解析for表达式，支持任意可迭代对象
        格式: variable in expression
        """
        # 查找 'in' 关键字的位置
        in_index = for_expr.lower().find(' in ')
        if in_index == -1:
            raise PseudoInstructionError(f"for循环格式错误，需要 '变量 in 表达式': {for_expr}")

        var_name = for_expr[:in_index].strip()
        iter_expr = for_expr[in_index + 4:].strip()

        # 变量名必须是有效的Python标识符
        if not var_name.isidentifier():
            raise PseudoInstructionError(f"无效的变量名: {var_name}")

        return var_name, iter_expr

    def __iter__(self):
        """返回迭代器对象本身（满足可迭代对象协议）"""
        return Gcode_Iterator(self.processed_lines,self.for_next_map,self.funs_implementation,self.verbose)


class  Gcode_Iterator:
    def __init__(self,
                 preprocessed_lines:List[ProcessedLine],
                 for_next_map: Dict[int, int],
                 funs_implementation=None,verbose=False):
        self.verbose = verbose

        self.variables: Dict[str, Any] = {}                             # 变量存储

        self.for_next_map = for_next_map                                # for的ip -> next的ip
        self.next_for_map:Dict[int, int] = {}                           # next的ip -> for的ip
        for key,item in self.for_next_map.items():
            self.next_for_map[item]=key

        self.processed_lines: List[ProcessedLine] = preprocessed_lines  # 预处理后的行
        self.for_stack: List[dict] = []                                 # 运行时循环栈

        # 自定义函数实现
        self.funs_implementation = funs_implementation

        # 创建安全的执行环境
        self.safe_globals = {
            '__builtins__': None,
            'True': True,
            'False': False,
            'None': None,
            'math': __import__('math'),
            'time': __import__('time'),
            'os': __import__('os'),
            'random': __import__('random'),
            'abs': abs,
            'int': int,
            'float': float,
            'str': str,
            'len': len,
            'min': min,
            'max': max,
            'round': round,
            'range': range,
            'list': list,
            'dict': dict,
            'set': set,
            'tuple': tuple,
        }

        self.next_ip=0

    def __next__(self)->Tuple[int,str]:
        #line number and gcode.
        while(True):
            if self.next_ip >= len(self.processed_lines):
                raise StopIteration

            current_ip = self.next_ip
            current_line = self.processed_lines[current_ip]
            if self.verbose:
                print(f"line#{current_line.line_num+1}:")       #行号从1开始显示
                print(f"    type:{current_line.line_type}")
                print(f"    content:<{current_line.original_content}>")
                processed_content = current_line.processed_content
                print(f"    processed_content:<{processed_content}>")

            self.next_ip,gcode_str = self.execute_line(current_ip)

            # 只有GCODE行才返回，其他行（伪指令、注释等）继续循环
            if gcode_str.strip():
                return current_ip,gcode_str.strip().upper()

            # 其他行（伪指令、注释等）不返回，继续循环


    def execute_line(self, current_ip: int) ->Tuple[int,str]:
        """
        执行一行预处理后的行
        Args:
            processed_line: 预处理后的行对象
            current_ip: 当前指令指针位置
        Returns:
            int: 下一行的指令指针位置
        """
        processed_line = self.processed_lines[current_ip]
        # 根据行类型执行
        if processed_line.line_type == LineType.GCODE:
            return self._execute_gcode(processed_line.processed_content, current_ip)    # G代码

        elif processed_line.line_type == LineType.PSEUDO_VAR:
            return self._execute_var(processed_line.processed_content, current_ip)

        elif processed_line.line_type == LineType.PSEUDO_FOR:
            return self._execute_for(processed_line.processed_content, current_ip)

        elif processed_line.line_type == LineType.PSEUDO_NEXT:
            return self._execute_next(processed_line.processed_content, current_ip)

        elif  processed_line.line_type == LineType.PSEUDO_FUNCTION:
            return self._execute_function(processed_line.processed_content, current_ip)

        elif processed_line.line_type == LineType.PSEUDO_IF:
            return self._execute_if(processed_line.processed_content, current_ip)

        elif processed_line.line_type == LineType.PSEUDO_GOTO:
            return self._execute_goto(processed_line.processed_content, current_ip)

        # COMMENT_OR_EMPTY和UNSUPPORT_PSEUDO直接继续下一行
        return current_ip+1,""

    def _execute_gcode(self,content: DynamicString, current_ip: int) -> Tuple[int,str]:
        real_gcode=content.eval(self.evaluate_expression)
        return current_ip+1,real_gcode

    def _eval_dynamic_string(self,dynamic_str_obj:Dict[str,any]) -> str:
        # dynamic_str_obj的内容为:
        #   {"f_string": template_string,
        #   "param_dict": varname_expression_pair}
        var_value_pair = {}
        for var, express in dynamic_str_obj["param_dict"].items():
            var_value_pair[var] = self.evaluate_expression(express)
            if not (type(var_value_pair[var]) in (int, float)):
                raise PseudoInstructionError(
                    f"'{express}'不是数值.")
        real_string = dynamic_str_obj["f_string"].format(**var_value_pair)
        return real_string

    def _execute_function(self, content: dict, current_ip: int) -> Tuple[int,str]:
        """
        执行函数调用
        content: {'name': 函数名, 'params': [参数表达式列表]}
        """
        func_name = content['name']
        param_exprs = content['params']

        if self.funs_implementation is None:
            raise PseudoInstructionError(f"Line#{current_ip}:未提供函数实现，无法调用函数'{func_name}'")

        # 检查函数是否存在
        if not hasattr(self.funs_implementation, func_name):
            raise PseudoInstructionError(f"Line#{current_ip}:函数未定义'{func_name}'")

        func = getattr(self.funs_implementation, func_name)
        if not callable(func):
            raise PseudoInstructionError(f"Line#{current_ip}:'{func_name}' 不是可调用的函数")

        try:
            #param_exprs is the list of DynamicString:
            # 计算参数值
            param_values = []
            real_params = []
            for expr in param_exprs:
                # 参数表达式可以使用变量
                real_expr = expr.eval(self.evaluate_expression)
                real_params.append(real_expr.strip())

                value = self.evaluate_expression(real_expr)
                param_values.append(value)

            # 调用函数way1:
            result = func(*param_values)

            # 调用函数way2:
            # funcall_str=f"funs_implementation.{func_name}({','.join(real_params)})"
            # result = self.evaluate_expression(funcall_str,local_vars={"funs_implementation":self.funs_implementation})
            print(f"Calling function:{func_name}({','.join(real_params)}),result is {result}")

            #TODO if function return gcode string, we can also support it simply return the result.
            if isinstance(result,str):
                return current_ip + 1, result
            else:
                return current_ip + 1,""

        except PseudoInstructionError:
            raise
        except Exception as e:
            raise PseudoInstructionError(f"Line#{current_ip}: {func_name}函数调用错误'{str(e)}'")
    def _execute_for(self, content: dict, current_ip: int) -> Tuple[int,str]:
        """执行for指令"""
        var_name = content['var']
        iter_expr = content['iter']

        try:
            iterable = self.evaluate_expression(iter_expr)

            # 检查是否可迭代
            try:
                iterator = iter(iterable)
            except TypeError:
                raise PseudoInstructionError(f"Line#{current_ip}:表达式{iter_expr}不可迭代")

            # 获取第一个值
            try:
                first_value = next(iterator)
                self.variables[var_name] = first_value
                # 记录循环信息
                self.for_stack.append({
                    'var': var_name,
                    'iterator': iterator,
                    'for_ip': current_ip,
                })
                if self.verbose:
                    print(f"{PREFIX_LEVEL1}开始循环 {var_name} = {first_value}")
                return current_ip+1,""  # 执行下一行

            except StopIteration:
                # 空的可迭代对象，跳过整个循环体
                # 找到对应的next指令位置
                if current_ip in self.for_next_map:
                    next_ip = self.for_next_map[current_ip]
                    if self.verbose:
                        print(f"{PREFIX_LEVEL1}可迭代对象为空，跳过循环到行 {next_ip + 1}")
                    return next_ip + 1,""  # 跳转到next的下一行
                else:
                    # 如果没有找到对应的next，假设下一行就是循环体结束
                    return current_ip + 1,""

        except Exception as e:
            raise PseudoInstructionError(f"Line#{current_ip}:for循环初始化{iter_expr}错误'{str(e)}'")

    def _execute_next(self, content: dict, current_ip: int) -> Tuple[int,str]:
        """执行next指令"""
        var_name = content['var']

        # 查找对应的for循环
        if not self.for_stack:
            raise PseudoInstructionError(f"Line#{current_ip}:next变量{var_name}没有对应的for")

        loop_info = self.for_stack[-1]
        if loop_info['var'] != var_name:
            raise PseudoInstructionError(f"Line#{current_ip}:next变量{loop_info['var']}, 得到{var_name}，变量不匹配.")

        iterator = loop_info['iterator']

        try:
            # 尝试获取下一个值
            next_value = next(iterator)
            self.variables[var_name] = next_value
            if self.verbose:
                print(f"{PREFIX_LEVEL1}继续循环 {var_name} = {next_value}")
            # 跳转到for后面的第一条指令
            return loop_info['for_ip'] + 1,""

        except StopIteration:
            # 循环结束
            self.for_stack.pop()
            if self.verbose:
                print(f"{PREFIX_LEVEL1}循环结束")
            return current_ip+1,""  # 执行下一行

    def _execute_if(self, content: dict, line_num: int) -> Tuple[int,str]:
        """
           执行if指令，支持三种格式
           """
        try:
            # 计算条件
            result = self.evaluate_expression(content['condition'])

            if not result:
                # 条件不成立，继续下一行
                if self.verbose:
                    print(f"{PREFIX_LEVEL1}条件不成立，继续下一行")
                return line_num + 1,""

            # 条件成立，根据类型执行不同操作
            if self.verbose:
                print(f"{PREFIX_LEVEL1}条件成立，执行{content['type']}操作")

            if content['type'] == 'goto':
                # 格式1: 跳转到标签
                target = int(content['target'])
                if self.verbose:
                    print(f"{PREFIX_LEVEL1}跳转到行 {target}")
                return target,""

            elif content['type'] == 'assignment':
                # 格式2: 变量赋值
                name = content['var_name']
                expr = content['expr']
                value = self.evaluate_expression(expr)
                self.variables[name] = value
                if self.verbose:
                    print(f"{PREFIX_LEVEL1}赋值 {name} = {value}")
                return line_num + 1,""

            elif content['type'] == 'gcode':
                # 格式3: 生成并执行G代码
                # processed_content={
                #         'type': 'gcode',
                #         'condition': condition,
                #         'gcode': DynamicString
                #     }

                # 评估表达式并生成最终的G代码
                real_gcode = content['gcode'].eval(self.evaluate_expression)
                if self.verbose:
                    print(f"{PREFIX_LEVEL1}生成G代码: {real_gcode}")

                return line_num + 1,real_gcode
            else:
                raise PseudoInstructionError(f"Line#{line_num}:未知的if类型{content['type']}")

        except Exception as e:
            raise PseudoInstructionError(f"Line#{line_num}:if执行错误: {str(e)}")

    def _execute_goto(self, content: dict, line_num: int) -> Tuple[int,str]:
        """执行goto指令"""
        target = int(content['target'])
        if self.verbose:
            print(f"{PREFIX_LEVEL1}跳转到行 {target + 1}")
        return target,""

    def _execute_var(self, content: dict, line_num: int) -> Tuple[int,str]:
        """执行var指令"""
        name = content['name']
        expr = content['expr']

        try:
            value = self.evaluate_expression(expr)
            self.variables[name] = value
            if self.verbose:
                print(f"{PREFIX_LEVEL1}定义变量{name} = {value}")
            return line_num+1,""
        except Exception as e:
            raise PseudoInstructionError(f"Line#{line_num}:变量{expr}定义错误'{str(e)}'")

    def evaluate_expression(self, expr: str, local_vars: Dict = None) -> Any:
        """安全地计算Python表达式"""
        vars_dict = self.variables.copy()
        if local_vars:
            vars_dict.update(local_vars)

        safe_dict = self.safe_globals.copy()
        safe_dict.update(vars_dict)

        try:
            result = eval(expr, {"__builtins__": None}, safe_dict)
            return result
        except Exception as e:
            raise PseudoInstructionError(f"表达式{expr}计算错误: {str(e)}")
