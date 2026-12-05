#version 450
// Reads VertexIndex, so the converted vertex function goes through the raster adapter, which accepts only the AIR
// versions of the two targets it knows.
layout(location = 0) out vec4 color;
void main() {
    vec2 corner = vec2(float(gl_VertexIndex & 1), float((gl_VertexIndex >> 1) & 1));
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
    color = vec4(corner, 0.0, 1.0);
}
