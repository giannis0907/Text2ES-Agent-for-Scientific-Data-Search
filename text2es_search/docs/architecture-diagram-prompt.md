# Architecture Diagram Prompt

Create a clean academic system architecture diagram in SIGMOD/VLDB style.

The diagram illustrates a multi-object storage architecture for a template-driven data platform built on RustFS object storage and Elasticsearch.

Requirements:  

- White background, minimalistic, professional, academic style  
- Use boxes, arrows, and labels only (no decorative elements)  
- Flat design, thin lines, soft colors (blue, gray, light green)  
- Clearly separated layers

Structure:

1. Top Layer: "Query Interface"  
      - User query enters system

2. Middle Layer (Search Layer):  
      - Box: "Elasticsearch (Metadata Index)"  
      - Contains:  
           - record_id  
           - searchable fields (meta, content, template fields)  
           - record_object_key  
           - attachment_ids  
      - Label: "Metadata Search & Filtering"

3. Right Side Layer (Object Storage):  
      - Title: "RustFS Object Storage"  
      - Three sub-boxes:

        a) "Record Object"  
           - record_id  
           - meta  
           - content  
           - attachment_ids

        b) "Attachment Metadata Objects"  
           - file_id  
           - file_name  
           - object_key  
           - mime_type

        c) "Attachment Data Objects"  
           - binary data (image, pdf, log)

4. Arrows:  
      - User → Elasticsearch (query)  
      - Elasticsearch → returns record_object_key  
      - record_object_key → Record Object  
      - Record Object → attachment_ids → Attachment Metadata Objects  
      - Attachment Metadata → object_key → Attachment Data Objects

5. Add labels to arrows:  
      - "Search"  
      - "Return Object Key"  
      - "Fetch Record"  
      - "Resolve Attachments"  
      - "Fetch Binary Data"

6. Show logical flow from left to right

7. Title at top:  
      "Multi-Object Storage and Retrieval Architecture Based on RustFS and Elasticsearch"

Output:  

- clean vector-style diagram  
- readable text  
- suitable for academic paper
