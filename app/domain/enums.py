from enum import StrEnum

# 异常类型
class AnomalyType(StrEnum):
    SHIPMENT_TIMEOUT = "SHIPMENT_TIMEOUT"        # 发货超时
    LOGISTICS_STALLED = "LOGISTICS_STALLED"      # 物流停滞
    OUT_OF_STOCK = "OUT_OF_STOCK"                # 缺货

# 工单/事件状态
class CaseStatus(StrEnum):
    DETECTED = "DETECTED"                        # 已识别
    INVESTIGATING = "INVESTIGATING"              # 调查中
    PLANNED = "PLANNED"                          # 已制定方案
    WAITING_APPROVAL = "WAITING_APPROVAL"        # 待审批
    EXECUTING = "EXECUTING"                      # 执行中
    MONITORING = "MONITORING"                    # 持续观察
    RESOLVED = "RESOLVED"                        # 已闭环 / 已解决
    NEED_MORE_INFORMATION = "NEED_MORE_INFORMATION" # 需要补充信息
    PLAN_REJECTED = "PLAN_REJECTED"              # 方案驳回
    EXECUTION_FAILED = "EXECUTION_FAILED"        # 执行失败
    ESCALATED = "ESCALATED"                      # 已升级
    CANCELLED = "CANCELLED"                      # 已取消

# 风险等级
class RiskLevel(StrEnum):
    LOW = "LOW"                                  # 低风险
    MEDIUM = "MEDIUM"                            # 中风险
    HIGH = "HIGH"                                # 高风险

# 处理动作类型
class ActionType(StrEnum):
    CREATE_OPERATION_TASK = "CREATE_OPERATION_TASK" # 创建运营任务
    SEND_CUSTOMER_NOTIFICATION = "SEND_CUSTOMER_NOTIFICATION" # 向客户发送通知
    ESCALATE_TO_HUMAN = "ESCALATE_TO_HUMAN"      # 人工升级处理
    NO_ACTION = "NO_ACTION"                      # 无动作
