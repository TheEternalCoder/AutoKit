"""The Screen Finder action names (light: no OpenCV), shared by the engine and the pages."""

# the texts are what the user sees
A_KEY = "Press key"
A_TYPE = "Type text"
A_MOVE_FOUND = "Move to found spot"
A_MOVE_XY = "Move to X,Y"
A_LCLICK_FOUND = "Left click on spot"
A_RCLICK_FOUND = "Right click on spot"
A_LCLICK_HERE = "Left click here"
A_RCLICK_HERE = "Right click here"
A_WAIT = "Wait (ms)"
A_BEEP = "Beep"
ACTION_TYPES = [A_KEY, A_TYPE, A_MOVE_FOUND, A_MOVE_XY, A_LCLICK_FOUND,
                A_RCLICK_FOUND, A_LCLICK_HERE, A_RCLICK_HERE, A_WAIT, A_BEEP]
NEEDS_VALUE = {A_KEY, A_TYPE, A_MOVE_XY, A_WAIT}
MAX_ACTIONS = 8
