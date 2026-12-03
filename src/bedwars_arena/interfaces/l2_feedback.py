"""Public L2 feedback contains no internal identifiers or hidden target causes."""
from copy import deepcopy

TARGET_REASONS = {'INVALID_TARGET','TARGET_GONE','TARGET_CHANGED','TARGET_HIDDEN','OCCLUDED',
                  'UNKNOWN_REFERENCE','STALE_REFERENCE','TARGET_INVALIDATED'}
PUBLIC_REASONS = {'OK','MALFORMED','UNKNOWN_ACTION','INVALID_ID','DUPLICATE_ID_CONFLICT',
                  'STALE_OBSERVATION','ROUND_CLOSED','INVALID_BINDING','CHANNEL_CONFLICT',
                  'GROUP_LIMIT','UNSUPPORTED_PROTOCOL','WRONG_LIFE','NO_CHANGE','CANCELLED',
                  'ITEM_NOT_HELD','OUT_OF_RANGE','BAD_FACING','OUT_OF_BOUNDS','INSUFFICIENT_RESOURCES',
                  'INVENTORY_FULL','PROTECTED_REGION','UNSUPPORTED_BLOCK','OCCUPIED',
                  'TARGET_LEVEL_CHANGED','FEATURE_UNAVAILABLE','QUEUE_FULL','PRICE_LIMIT','COMPLETED','DAMAGED',
                  'HELD_ITEM_CHANGED','LIFE_ENDED','REPLACED','ALREADY_OWNED','FAILED'}


def public_reason(reason):
    if reason in TARGET_REASONS: return 'INVALID_TARGET'
    return reason if reason in PUBLIC_REASONS else 'FAILED'


def public_result(value, *, _plain=False):
    keys=('request_id','decision_round_id','status','reason','processed_tick')
    result=({key:value[key] for key in keys} if _plain else {key:deepcopy(value[key]) for key in keys})
    result['reason']=public_reason(result['reason'])
    return result


def public_receipt(value):
    return {'request_results':[public_result(result) for result in value['request_results']],
            'packet_errors':[{'reason':public_reason(error['reason']),
                              'decision_round_id':error.get('decision_round_id')}
                             for error in value['packet_errors']]}
