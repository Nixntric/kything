# Controller Overlay

![The overlay from the front and from behind, with some buttons held](overlay.png)

`python3 overlay.py` shows a live 3D controller, for OBS. Sticks, triggers and buttons move with the real one, and pressed triggers and paddles shine through the body. Settings are in the menu at the top of the window. Drag to look around, scroll to zoom.

Tilt and back paddles need a pad that sends them in 8BitDo's D-Input layout (`2dc8:6012`, `2dc8:6007`). Any other controller shows without them. The overlay shows how the pad is turned, not where it is; left/right heading can creep, and "Face forward" (or pressing both sticks in) resets it.

Needs GTK 4, PyOpenGL, numpy and pycairo: `apt install python3-gi gir1.2-gtk-4.0 python3-opengl python3-numpy python3-cairo`.

`render_test.py out.png` draws the model without a window. `check_motion.py FILE` checks a recording's gyro against gravity.
