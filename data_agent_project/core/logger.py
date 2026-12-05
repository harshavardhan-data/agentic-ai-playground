import logging
import json
from datetime import datetime,UTC
import os

class JSONFormatter(logging.Formatter):
    def format(self,record):
        log_record={
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
            "module": record.module,
            "funcName": record.funcName,
            "line_no":record.lineno,
        }
        


        # Include any extra kwargs passed to the logger
        if hasattr(record, 'extra_data'):
            log_record.update(record.extra_data)
        if record.exc_info:
            log_record["exception"]=self.formatException(record.exc_info)
        return json.dumps(log_record)



class KVFormatter(logging.Formatter):
    def format(self, record):
        base = f"{record.levelname:<7} {record.module}:{record.lineno} {record.getMessage()}"
        if hasattr(record, "extra_data"):
            extras = " ".join(f"{k}={v}" for k, v in record.extra_data.items())
            base += f" | {extras}"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base

def get_logger(name):
    logger=logging.getLogger(name)
    if not logger.handlers:
    
        stream=logging.StreamHandler()
        stream.setFormatter(JSONFormatter())
        os.makedirs("logs",exist_ok=True)
        fileh=logging.FileHandler("logs/app.log")
        fileh.setFormatter(KVFormatter())
        logger.addHandler(stream)
        logger.addHandler(fileh)
        logger.setLevel(logging.INFO)
            
    return logger