"""Draw synthetic repository-list pages without using any actual repository data."""

import cv2
import numpy as np


def dark_list(*, width=1120, rows=34, repeated=False, dense=False, hovered=None):
    pitch = 84
    result = np.full((rows*pitch, width, 3), (29, 22, 16), dtype=np.uint8)
    font = cv2.FONT_HERSHEY_SIMPLEX
    for row in range(rows):
        y = row*pitch
        if row == hovered:
            result[y:y+pitch] = (67, 55, 45)
        code = 1234 if repeated else (1373*row+1297) % 9919
        cv2.line(result, (0, y), (width-1, y), (48, 41, 34))
        cv2.putText(result, f"demo/repo-{code:04}", (31, y+28), font, .55, (236, 171, 83), 1, cv2.LINE_AA)
        cv2.putText(result, "Sample package for rendering tests", (31, y+48), font, .42,
                    (142, 135, 125), 1, cv2.LINE_AA)
        cv2.putText(result, "Python   MIT license   Updated recently", (31, y+68), font, .37,
                    (119, 112, 103), 1, cv2.LINE_AA)
        if dense:
            cv2.putText(result, "Sample release status and automated checks", (355, y+28), font, .48,
                        (164, 151, 139), 1, cv2.LINE_AA)
            cv2.putText(result, "Changes available   Open issues   Recent activity", (355, y+48), font, .44,
                        (133, 122, 113), 1, cv2.LINE_AA)
        cv2.rectangle(result, (width-108, y+17), (width-29, y+39), (73, 64, 56), 1)
        cv2.putText(result, "Star", (width-85, y+32), font, .40, (168, 155, 141), 1, cv2.LINE_AA)
    return result
